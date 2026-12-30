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
- **Deploy to Production:** logs in to the production box over Tailscale SSH as the
  unprivileged `deploy` user, writes the three lines to
  `/var/lib/prod-deploy/sheetpredict/request`, and runs
  `sudo -n /usr/local/sbin/prod-deploy-sheetpredict`. That root-owned wrapper (below)
  checks the request, checks the commit is on `main`, has the box pull those two digests
  and start them with `scripts/deploy/deploy_images.sh` (the script staging uses), and
  runs the same health gate as staging: `/health/ready`, the per-subsystem probe, and the
  frontend probe. Its exit code is the run's verdict.

  A promote fails with "no matching artifact" right after a staging deploy whose gate
  failed: staging's record then names images no run passed. Fix staging first, or
  redeploy the last good commit to staging, then promote.

There is no required reviewer: production changes go live without waiting on the owner
(the owner's rule, 30 Dec 2026). The `Production` environment accepts deployments from
`main` only, and the workflow refuses to run from any other ref.

## Roll back

Actions → **Deploy (Production)** → Run workflow, branch `main`, mode `rollback`.

Each deploy keeps the record it replaced as `.deploy-images.previous.env` in the deploy
directory, and keeps those two images on the box. A rollback names no images: the
wrapper reads that record on the box and deploys it with the same script and health
gate, so CI can never choose what production rolls back to. Running `rollback` again goes forward again, because
the rollback keeps the record it replaced in turn.

Read these before rolling back:

- **The record moves before the health gate.** The deploy records the new images as soon
  as they start, then runs the gate. After a red deploy, production runs the new images
  and `previous` names the last good ones. Roll back **once** to return to them. A second
  `rollback` goes forward onto the images that just failed, so check
  `.deploy-images.previous.env` before running it twice.
- **The first deploy has no previous record.** A rollback then refuses before touching
  anything.
- **Data changes aren't rolled back.** A rollback swaps images only. If the newer backend
  changed stored documents or indexes, check that the older one still reads them before
  rolling back across that change.

By hand on the box, as root, in `/opt/sheetpredict`:

```bash
cat .deploy-images.env            # what runs now
cat .deploy-images.previous.env   # what a rollback deploys
```

## Settings

**On the production box,** in the deploy directory, `.env.production` (mode 600) holds
every application setting. `.env.production.example` in the repo lists them. Exactly
one env file may be there: `compose.sh` and `deploy_images.sh` refuse a directory with
none or with both, and the file's name decides `ENVIRONMENT`.

**In GitHub,** the `Production` environment holds only what reaching the box needs:

| Name | Kind | What it is |
| --- | --- | --- |
| `HOST` | secret | The production box's bare tailnet machine name. |
| `SSH_KNOWN_HOSTS` | secret | The box's pinned host key, labelled with `HOST`. |
| `DEPLOY_USER` | variable | `deploy`, the box's unprivileged deploy account. |

There is no SSH key: Tailscale SSH authorizes the runner. `TS_OAUTH_CLIENT_ID` and
`TS_OAUTH_SECRET` are repository secrets, shared with staging, and the tailnet policy
must let `tag:ci` SSH to the production box as `deploy`. A run with any of these missing
fails and names it, rather than skipping.

## The box's side (installed once by an operator)

The production box is shared with other businesses, so CI never gets root or the
docker group there. Its only privileged act is one root-owned wrapper, run with no
arguments. The wrapper fixes the deploy directory (`/opt/sheetpredict`), the image
names and the health checks, reads its request with `deploy`'s privileges, and runs
only scripts from a commit GitHub reports is on `main`. CI uploads no file to run.

As root, from a checkout of a commit on `main`:

```bash
install -o root -g root -m 0755 scripts/deploy/prod-deploy-sheetpredict /usr/local/sbin/
install -d -o root -g root -m 0755 /var/lib/prod-deploy/sheetpredict
# deploy cannot create files there; it may only overwrite this one (the wrapper checks
# its owner and that it has a single link):
install -o deploy -g deploy -m 0600 /dev/null /var/lib/prod-deploy/sheetpredict/request
# in the box's sudoers file for deploy, beside the other apps' lines:
deploy ALL=(root) NOPASSWD: /usr/local/sbin/prod-deploy-sheetpredict ""
```

The wrapper empties the request as soon as it reads it, so each request is used once.
A refused request needs a new workflow run. For a promote, the wrapper asks GitHub's
compare API without a token (60 calls an hour per address) and refuses when GitHub
can't answer. A rollback asks nothing: its commit comes from the box's own record and
was on `main` when it was deployed. `/opt/sheetpredict` and its `scripts/deploy` must
be root-owned and not group- or world-writable (and `scripts/ops/verify-backup-config.sh`, which the backup job runs), or the wrapper runs nothing. Its exit code is the run's verdict:

| Exit | Meaning |
| --- | --- |
| 0 | Deployed and healthy. |
| 1 | Refused; nothing on the box changed. The log says why. |
| 3 | Another SheetPredict deploy is running. |
| 4 | Deployed, but the health gate failed: the new images run unchecked. The log ends with `backend_state.sh`'s report. Roll back once, or fix forward. |

`/opt/sheetpredict` is a root-owned clone of this repository holding `.env.production`.
A change to the wrapper takes effect only when an operator installs it again.

**Edge config.** The nginx site is installed once by hand, not by the deploy:
render `nginx-staging.conf` (the template both environments use) with
`scripts/deploy/apply_nginx_conf.sh`, `NGINX_ENV_FILE=.env.production` and
`NGINX_TARGET=/etc/nginx/sites-available/sheetpredict-production.conf`, as root. It
runs `nginx -t` and restores the previous file on failure. The template's robots map
makes `www.sheetpredict.app` the only indexable host. The box's nginx serves other
sites: touch only that site file and its link, and check the other sites still answer
after the reload. The script writes nothing while `NGINX_SERVER_NAME` is blank, so set
it in `.env.production` once the certificate exists, then run it.

**Accepted residual risk (#1330).** The wrapper checks that the commit is on `main`, but
only the shape of the two digests. The link between the digests and the commit is the
workflow's `staging-passed` check, in CI. Someone able to write the request as `deploy`
could pair a `main` commit with another image from this repository's registry path.
#1330 adds an on-box check of each image's revision label.

## Daily jobs

`production-jobs.yml` runs the app's own maintenance on the box, one job per run, through
the same wrapper: the request is `MODE=job` and `JOB=<name>`, and the wrapper refuses any
name not on its list. A job deploys nothing and reads no registry token.

| Job | Schedule (UTC) | What runs |
| --- | --- | --- |
| `reconcile` | 06:51 | `app.billing.subscription_counts before`, `app.billing.reconcile_subscriptions --apply`, `app.billing.subscription_counts after`, in the backend container. Without the first count nothing is applied. |
| `academic-recheck` | 07:51 | `app.billing.academic_recheck --apply`, which acts only where `ACADEMIC_RECHECK_ENABLED=true` is in `.env.production` (unset: it reads and counts). |
| `backup-check` | 05:21 | `scripts/ops/verify-backup-config.sh` against the production Atlas cluster, with the key read from `/root/sheetpredict-atlas-ops.env` (root, 0600, `NAME=value` lines for `ATLAS_PUBLIC_KEY`, `ATLAS_PRIVATE_KEY`, `ATLAS_GROUP_ID`, `ATLAS_CLUSTER_NAME`; nothing else in it is read). It runs on the box because the key's Atlas access list admits the box, not GitHub's runners. |

A job's exit status is the wrapper's, after the line `[prod-deploy] job <name> exited <n>`;
without that line no job ran (1 refused, 3 a deploy held the lock). A run that does not exit
0 opens a `[P2]` issue for that job, and the next clean run closes it. By hand: Actions →
**Production daily jobs** → Run workflow, branch `main`, pick the job. The wrapper runs the
job's scripts from `/opt/sheetpredict`, so after a change to them (or to the wrapper) an
operator moves that checkout to `main` and installs the wrapper again.

## Ports

Both environments publish the backend on `127.0.0.1:8010` and the frontend on
`127.0.0.1:3011`, loopback only, reached through nginx. Check that both are free on a
box before its first deploy.
