#!/bin/zsh
set -e
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
umask 077
if curl --noproxy '*' -fsS http://127.0.0.1:8977/api/openapi.json 2>/dev/null |grep -q '作业联测'; then
    open http://127.0.0.1:8977/
    exit 0
fi
python3 ops/bootstrap.py
docker compose up -d --wait db
if [[ ! -x .venv/bin/python ]]; then
    uv venv --python 3.12
    uv pip install -r requirements-dev.txt
fi
if [[ ! -e web/dist/index.html ]]; then
    (cd web; npm ci; npm run build)
fi
.venv/bin/alembic upgrade head
.venv/bin/python -m server.seed
.venv/bin/python -m server.worker >>.local/worker.log 2>&1 &
worker=$!
trap 'kill "$worker" 2>/dev/null || true' EXIT
echo "虚构测试账号见 .local/联测账号.txt。保留本窗口以运行服务，按 Ctrl+C 停止。"
( for i in {1..30}; do if curl --noproxy '*' -fsS http://127.0.0.1:8977/ >/dev/null 2>&1; then open http://127.0.0.1:8977/; exit; fi; sleep 1; done ) &
.venv/bin/uvicorn server.main:app --host 127.0.0.1 --port 8977 --no-access-log
