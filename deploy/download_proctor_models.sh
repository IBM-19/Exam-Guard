#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")/.."
if [ -x venv/bin/python ] && [ -z "${VIRTUAL_ENV:-}" ]; then
    exec venv/bin/python -m deploy.download_proctor_models "$@"
fi
exec python3 -m deploy.download_proctor_models "$@"
