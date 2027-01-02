#!/usr/bin/env bash
# Single entry point. Kathara runs unprivileged against the Docker daemon, so
# there is no sudoers setup and no host-namespace gymnastics — this works the
# same on Linux and macOS (Apple silicon included).
#
#   ./start.sh          development: source mounted, auto-reload, in this terminal
#   ./start.sh --prod   a server for a class: runs in the background, restarts by
#                       itself, and only the web app is reachable (docs/HOSTING.md)
#   ./start.sh --demo   look around: simulated labs and a sample class, in the
#                       background, on this computer only
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

mode=dev
case "${1:-}" in
  "") ;;
  --prod) mode=prod ;;
  --demo) mode=demo ;;
  *)
    echo "Usage: ./start.sh [--prod | --demo]" >&2
    exit 2
    ;;
esac

if ! docker info >/dev/null 2>&1; then
  echo "Docker does not appear to be running. Start Docker Desktop / the daemon and retry." >&2
  exit 1
fi

# Captures and traffic runs record which code produced them. The backend
# container sees only ./backend (no .git), so pass the commit in. Set
# AE3GIS_HOST_LABEL to name this machine in run results (e.g. "mac-studio").
if git rev-parse HEAD >/dev/null 2>&1; then
  export AE3GIS_GIT_COMMIT="${AE3GIS_GIT_COMMIT:-$(git rev-parse HEAD)}"
  if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    export AE3GIS_GIT_DIRTY=true
  fi
fi

if [ "$mode" = demo ]; then
  echo "Building and starting the demo in the background..."
  docker compose -f docker-compose.demo.yml up -d --build --wait
  echo "The demo is running: http://$(docker compose -f docker-compose.demo.yml port frontend 80)"
  echo "Stop it: docker compose -f docker-compose.demo.yml down"
  exit 0
fi

# Given in the shell, else in .env (which docker compose reads by itself).
given() {
  if [ -n "${!1+x}" ]; then
    [ -n "${!1}" ]
  else
    grep -Eqs "^[[:space:]]*(export[[:space:]]+)?$1[[:space:]]*=[[:space:]]*[\"']?[^\"'[:space:]#]" .env
  fi
}
if ! given AE3GIS_ADMIN_PASSWORD && ! given AE3GIS_ADMIN_TOKEN &&
  ! given AE3GIS_INSTRUCTOR_PASSWORD && ! given AE3GIS_INSTRUCTOR_TOKEN; then
  if [ "$mode" = prod ]; then
    echo "Accounts are off: everyone who can reach this server could create and destroy" >&2
    echo "containers on it. Set AE3GIS_ADMIN_PASSWORD in .env first (see .env.example)." >&2
    exit 1
  fi
  echo "Note: accounts are off, so anyone who can reach :3000 or :8000 has full access."
  echo "      For a class, set AE3GIS_ADMIN_PASSWORD (see README, \"Accounts\")."
fi

if [ "$mode" = prod ]; then
  echo "Building and starting AE3GIS in the background..."
  docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build --wait
  echo "AE3GIS is running: $(docker compose -f docker-compose.yml -f docker-compose.prod.yml port frontend 80)"
  echo "Logs: docker compose logs -f    Stop: docker compose down (labs and data stay)"
  exit 0
fi

echo "Starting AE3GIS (frontend :3000, backend :8000)..."
exec docker compose up --build
