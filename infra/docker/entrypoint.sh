#!/usr/bin/env sh
set -eu

exec uvicorn runbook_guard.app:app --host 0.0.0.0 --port 8080
