#!/usr/bin/env bash
# Deploys the newest main on the server (decision 0053): pull, build,
# stop the apps, migrate, start, in that order, stopping at the first
# failure. Run from anywhere as a user in the docker group:
#
#   scripts/deploy.sh
#
# Phone check-ins are down from "stop" until the apps are healthy again
# (usually under a minute), so deploy outside opening hours. The tunnel
# keeps running throughout. The admin app makes a backup when it starts.
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")/.."

step() { printf '\n==> %s\n' "$*"; }
fail() { printf '\ndeploy: %s\n' "$*" >&2; exit 1; }

# Deploy only main, and only what's committed: a local edit would be
# built into the image without ever being reviewed.
branch=$(git rev-parse --abbrev-ref HEAD)
[[ $branch == main ]] || fail "on branch '$branch', not main. Run: git switch main"
[[ -z $(git status --porcelain --untracked-files=no) ]] \
    || fail "the checkout has local changes (git status). Commit or discard them first."

step "Pulling main"
git pull --ff-only origin main

# Built while the old apps still run, so a failed build changes nothing.
step "Building the image"
docker compose build

step "Stopping the apps"
docker compose stop admin public

# If this fails, the apps stay stopped: the new image refuses to start on
# a database that isn't at the newest migration. Fix the cause, or
# restore the backup the admin app made at its last start.
step "Migrating the database"
docker compose run --rm admin alembic upgrade head \
    || fail "the migration failed; the apps are stopped. See docs/server-setup.md, \"Deploying\"."

step "Starting everything and waiting until healthy"
docker compose up -d --wait --wait-timeout 180 \
    || fail "the apps didn't become healthy. See: docker compose ps, docker compose logs admin public"

step "Done: $(git log -1 --format='%h %s')"
