#!/usr/bin/env bash
# Runs ON the server, as the deploy user, from /opt/supportai. GitHub Actions copies
# the files in deploy/ here and then calls:
#
#   ./deploy.sh <image> <tag>
#
# It pulls the image, applies database migrations, restarts the services, checks the
# public health URL, and goes back to the previous image if the check fails.
set -euo pipefail
cd "$(dirname "$0")"

IMAGE="${1:?image, e.g. ghcr.io/owner/repo-api}"
NEW_TAG="${2:?tag}"
[[ -f .env ]] || { echo "Missing /opt/supportai/.env" >&2; exit 1; }

dc() { docker compose --env-file .env --env-file release.env -f docker-compose.prod.yml "$@"; }

PREVIOUS_TAG=""
if [[ -f release.env ]]; then PREVIOUS_TAG="$(grep '^TAG=' release.env | cut -d= -f2- || true)"; fi

write_release() { printf 'IMAGE=%s\nTAG=%s\n' "$IMAGE" "$1" > release.env; }

domain="$(grep '^API_DOMAIN=' .env | cut -d= -f2- | tr -d "'\"")"
healthy() {
  for _ in $(seq 1 30); do
    if curl -fsS --max-time 5 "https://${domain}/api/v1/health" >/dev/null 2>&1; then return 0; fi
    sleep 5
  done
  return 1
}

write_release "$NEW_TAG"
dc pull

echo "Applying database migrations..."
# Migrations run before the new code starts. They must keep working with the old
# code too (add first, remove later), because a rollback does not undo them.
# Alembic prefers MIGRATION_DATABASE_URL (the owner login) over DATABASE_URL.
dc run --rm --no-deps api alembic upgrade head

echo "Starting services..."
dc up -d --remove-orphans

if healthy; then
  echo "Deployed ${NEW_TAG}."
  docker image prune -f >/dev/null
  exit 0
fi

echo "Health check failed." >&2
dc logs --tail=60 api worker >&2 || true
if [[ -n "$PREVIOUS_TAG" && "$PREVIOUS_TAG" != "$NEW_TAG" ]]; then
  echo "Rolling back to ${PREVIOUS_TAG}." >&2
  write_release "$PREVIOUS_TAG"
  dc up -d --remove-orphans
fi
exit 1
