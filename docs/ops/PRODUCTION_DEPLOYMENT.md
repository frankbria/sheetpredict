# Production deployment

Production runs what staging ran. `deploy.yml` builds both images once per commit on
`main`, pushes them to GHCR by digest, and deploys them to staging. Production gets
those same digests, unchanged, from `.github/workflows/deploy-production.yml`. Nothing
is built for production, and nothing reaches it any other way.

Staging's side is in [STAGING_DEPLOYMENT_GUIDE.md](STAGING_DEPLOYMENT_GUIDE.md).

## Promote staging to production

1. Check that staging is healthy on the commit you want. The latest `Deploy (Staging)`
   run on `main` is green, and `dev.sheetpredict.app` works.
2. Actions → **Deploy (Production)** → Run workflow, branch `main`, mode `promote`.

The run:

- **What staging runs:** reads `.deploy-images.env` on the staging box (the commit and the
  two digests its last deploy started). Then it checks that a successful `deploy.yml` run
  on `main` uploaded those exact three lines as its `staging-passed` artifact, which a
  run does only after its health gate passes. A record from a hand deploy, a branch, a
  run that skipped the deploy, or a re-run whose rebuilt images failed the gate has no
  matching artifact, and the promote stops. The artifacts are kept 90 days, so a commit
  staging passed longer ago than that is promoted by deploying it to staging again.
- **Deploy to Production:** has the production box pull those two digests and start
  them with `scripts/deploy/deploy_images.sh`, the script staging uses. Then it applies
  the edge config and runs the same health gate as staging: `/health/ready`, the
  per-subsystem probe, and the frontend probe.

There is no required reviewer: production changes go live without waiting on the owner
(the owner's rule, 30 Dec 2026). The `Production` environment accepts deployments from
`main` only, and the workflow refuses to run from any other ref.

## Roll back

Actions → **Deploy (Production)** → Run workflow, branch `main`, mode `rollback`.

Each deploy keeps the record it replaced as `.deploy-images.previous.env` in the deploy
directory, and keeps those two images on the box. A rollback deploys that record with
the same script and health gate. Running `rollback` again goes forward again, because
the rollback keeps the record it replaced in turn.

Read these before rolling back:

- **The record moves before the health gate.** The deploy records the new images as soon
  as they start, then applies the edge config and runs the gate. After a red deploy,
  production runs the new images and `previous` names the last good ones. One
  `rollback` returns to them. A second `rollback` goes forward onto the images that just
  failed, so check `.deploy-images.previous.env` before running it twice.
- **A failed edge step stops the run before the gate.** The new images are running and
  recorded, but unchecked. Fix the edge config (the log names the `nginx -t` error) and
  re-run the promote, or roll back.
- **Data changes aren't rolled back.** A rollback swaps images only. If the newer backend
  changed stored documents or indexes, check that the older one still reads them before
  rolling back across that change.

By hand on the box, as the deploy user, in the deploy directory:

```bash
cat .deploy-images.env            # what runs now
cat .deploy-images.previous.env   # what a rollback deploys
```

## Settings

**On the production box,** in the deploy directory, `.env.production` (mode 600) holds
every application setting. `.env.production.example` in the repo lists them. Exactly
one env file may be there: `compose.sh` and `deploy_images.sh` refuse a directory with
none or with both, and the file's name decides `ENVIRONMENT`.

**In GitHub,** the `Production` environment holds only the deploy credentials:

| Secret | What it is |
| --- | --- |
| `SSH_KEY` | Private key for `DEPLOY_USER` on `HOST`. |
| `HOST` | The production box's bare tailnet machine name. |
| `SSH_KNOWN_HOSTS` | The box's pinned host key, labelled with `HOST`. |
| `DEPLOY_USER` | The account that runs the deploy. |
| `DEPLOY_PATH` | The deploy directory (a checkout of this repository). |

`TS_OAUTH_CLIENT_ID` and `TS_OAUTH_SECRET` are repository secrets, shared with staging.
The tailnet's ACL must let `tag:ci` reach the production box on port 22. A run with any
production secret missing fails and names it, rather than skipping.

## Edge config

The deploy renders `nginx-staging.conf`, the one template both environments use, from
`NGINX_SERVER_NAME` and `NGINX_CERT_DIR` in `.env.production`. It installs the result as
`/etc/nginx/sites-available/sheetpredict-production.conf`. A failed `nginx -t` restores
the previous file and fails the run. The template's robots map makes
`www.sheetpredict.app` the only indexable host.

The box's nginx serves other sites too. The deploy touches only that one site file and
its link in `sites-enabled`, and reloads nginx only after `nginx -t` passes. So
`DEPLOY_USER` must be able to write that file, run `nginx -t` and reload nginx.

## Ports

Both environments publish the backend on `127.0.0.1:8010` and the frontend on
`127.0.0.1:3011`, loopback only, reached through nginx. Check that both are free on a
box before its first deploy.
