#!/bin/sh
# Build from pre-fetched wheels if Docker's network cannot reach package registries.
set -eu
cd "$(dirname "$0")/.."
arch=$(docker info --format '{{.Architecture}}')
case $arch in
  aarch64|arm64) target=aarch64 ;;
  amd64|x86_64) target=x86_64 ;;
  *) echo "请先确认目标 CPU 架构";exit 1;;
esac
mkdir -p .local
pkg=$(mktemp -d "$PWD/.local/image-XXXXXX")
trap 'rm -rf "$pkg"' EXIT
uv pip install --target "$pkg/libs" --python-platform "${target}-manylinux_2_28" --python-version 3.12 --only-binary=:all: -r requirements.txt
cp -R server migrations alembic.ini AGENTS.md docs "$pkg/"
mkdir -p "$pkg/web" "$pkg/exporters"
cp exporters/lab_export.pyz "$pkg/exporters/"
cp -R web/dist "$pkg/web/"
find "$pkg" -type d -name __pycache__ -prune -exec rm -rf {} +
cat > "$pkg/Dockerfile" <<'DOCKER'
FROM python:3.12-slim
WORKDIR /app
COPY . /app
ENV PYTHONPATH=/app/libs PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN DATABASE_URL=postgresql+psycopg://localhost/unused python -c "from server.main import app;from server import worker"
CMD ["python","-m","uvicorn","server.main:app","--host","0.0.0.0","--port","8000","--no-access-log"]
DOCKER
docker build --network=none -t labtraining-local:dev "$pkg"
