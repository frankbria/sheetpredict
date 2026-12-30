#!/usr/bin/env bash
# Print what a deploy directory runs, or what it would roll back to (#833). Runs ON THE
# BOX through on_box.sh:
#
#   scripts/deploy/on_box.sh scripts/deploy/read_record.sh            # running now
#   RECORD=previous scripts/deploy/on_box.sh scripts/deploy/read_record.sh  # the rollback
#
# (RECORD reaches the box through ON_BOX_FORWARD.) Prints exactly three lines,
# APP_VERSION=<40-hex commit>, BACKEND_IMAGE=<digest ref>, FRONTEND_IMAGE=<digest ref>,
# ready to append to $GITHUB_OUTPUT. They are public facts (a commit and two image
# digests), never a secret. A missing or malformed record prints nothing and exits 2,
# so a workflow can never deploy half a record or a tag that can move.
set -euo pipefail
: "${DEPLOY_PATH:?DEPLOY_PATH is not set}"
cd "$DEPLOY_PATH"

case "${RECORD:-current}" in
  current) file=.deploy-images.env ;;
  previous) file=.deploy-images.previous.env ;;
  *) echo "read_record: RECORD must be current or previous, not ${RECORD}" >&2; exit 2 ;;
esac
[ -f "$file" ] || { echo "read_record: no $file in the deploy directory" >&2; exit 2; }

value() { sed -nE "s/^$1=//p" "$file" | tail -n 1; }
app_version=$(value APP_VERSION)
backend=$(value BACKEND_IMAGE)
frontend=$(value FRONTEND_IMAGE)

digest='^ghcr\.io/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$'
[[ "$app_version" =~ ^[0-9a-f]{40}$ ]] || { echo "read_record: $file names no full commit" >&2; exit 2; }
[[ "$backend" =~ $digest ]] || { echo "read_record: $file names no backend digest" >&2; exit 2; }
[[ "$frontend" =~ $digest ]] || { echo "read_record: $file names no frontend digest" >&2; exit 2; }

printf 'APP_VERSION=%s\nBACKEND_IMAGE=%s\nFRONTEND_IMAGE=%s\n' "$app_version" "$backend" "$frontend"
