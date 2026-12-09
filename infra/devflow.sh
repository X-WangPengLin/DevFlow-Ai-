#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
compose=(docker compose -f infra/docker-compose.app.yml)
if [[ -n "${DEVFLOW_ENV_FILE:-}" ]]; then
  compose+=(--env-file "$DEVFLOW_ENV_FILE")
fi
case "${1:-}" in
  check) docker info --format '{{.ServerVersion}}'; "${compose[@]}" config --quiet ;;
  start) "${compose[@]}" up --build -d ;;
  status) "${compose[@]}" ps; curl -fsS "${DEVFLOW_ORIGIN:-http://localhost:3015}/health/ready" ;;
  stop) "${compose[@]}" stop ;;
  *) printf '%s\n' 'Usage: infra/devflow.sh check|start|status|stop'; exit 2 ;;
esac
