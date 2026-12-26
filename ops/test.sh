#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
set -a
. ./.env
set +a
name=labtest_$(openssl rand -hex 6)
export DATABASE_URL="postgresql+psycopg://lab:$POSTGRES_PASSWORD@127.0.0.1:55487/$name"
export LAB_STORAGE="$(mktemp -d "$PWD/.local/test-XXXXXX")"
docker compose exec -T db createdb -U lab "$name"
trap 'docker compose exec -T db dropdb -U lab "$name"; rm -rf "$LAB_STORAGE"' EXIT
.venv/bin/alembic upgrade head
.venv/bin/python -m pytest -q "$@"
