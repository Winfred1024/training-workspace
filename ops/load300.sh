#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")/.."
: "${LAB_DEMO_PASSWORD:?请先导出虚构账号的 LAB_DEMO_PASSWORD}"
mkdir -p .local/loadtests
LAB_RESULTS=$(mktemp -d ".local/loadtests/$(date -u +%Y%m%d_%H%M%S)_XXXXXX")
export LAB_RESULTS
echo "本次联测记录 $LAB_RESULTS"
exec .venv/bin/locust -f ops/locustfile.py --headless --host http://127.0.0.1:8977 \
  --users 300 --spawn-rate 300 --run-time 150s --only-summary \
  --csv "$LAB_RESULTS/run" --exit-code-on-error 1
