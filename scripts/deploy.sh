#!/usr/bin/env bash
# Deploys the newest main on the server (decision 0053): pull, build,
# stop the apps, back up, migrate, start, in that order, stopping at the
# first failure. Run from anywhere as a user in the docker group:
#
#   scripts/deploy.sh
#
# Phone check-ins are down from "stop" until the apps are healthy again
# (usually under a minute), so deploy outside opening hours. The tunnel
# keeps running throughout.
set -euo pipefail

cd "$(dirname "$(readlink -f "$0")")/.."

step() { printf '\n==> %s\n' "$*"; }
fail() { printf '\ndeploy: %s\n' "$*" >&2; exit 1; }

# Deploy only main, exactly as it is on GitHub: a local edit, an untracked
# file in the build context (a stray migration) or an unpushed commit
# would be built into the image without ever being reviewed.
branch=$(git rev-parse --abbrev-ref HEAD)
[[ $branch == main ]] || fail "on branch '$branch', not main. Run: git switch main"
[[ -z $(git status --porcelain) ]] \
    || fail "the checkout has local changes or untracked files (git status). Commit, discard or remove them first."

step "Pulling main"
script_before=$(git hash-object scripts/deploy.sh)
git pull --ff-only origin main
[[ $(git rev-parse HEAD) == $(git rev-parse origin/main) ]] \
    || fail "local main has commits that aren't on GitHub (git log origin/main..main). Deploy only what's pushed."
# Bash is still running the old copy of this file: start the new one, so
# a changed routine applies on this deploy already. The pull is then a
# no-op, and the new copy doesn't restart itself again.
if [[ $(git hash-object scripts/deploy.sh) != "$script_before" ]]; then
    step "deploy.sh changed: running the new version"
    exec scripts/deploy.sh
fi

# Built while the old apps still run, so a failed build changes nothing.
step "Building the image"
docker compose build

step "Stopping the apps"
docker compose stop admin public

# A backup of the database as it is now, before the migration touches it.
# The new image's code makes it; the app's own backups keep the folder
# tidy later (the newest of each day is kept).
step "Backing up the database"
backup=$(docker compose run --rm --no-TTY admin python -c \
    "from app.core import backups; print(backups.make().name)" | tail -n 1) \
    || fail "the backup failed; nothing was migrated, the apps are stopped. Fix the cause (the error above) and run scripts/deploy.sh again."
printf 'Backup: data/backups/%s\n' "$backup"

# If this fails, the apps stay stopped: the new image refuses to start on
# a database that isn't at the newest migration.
step "Migrating the database"
docker compose run --rm admin alembic upgrade head \
    || fail "the migration failed; the apps are stopped. To go back, restore data/backups/$backup (docs/server-setup.md, \"Deploying updates\")."

step "Starting everything and waiting until healthy"
docker compose up -d --wait --wait-timeout 180 \
    || fail "the apps didn't become healthy. See: docker compose ps, docker compose logs admin public. The backup from before the migration: data/backups/$backup"

step "Done: $(git log -1 --format='%h %s')"
