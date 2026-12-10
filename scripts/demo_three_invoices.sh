#!/usr/bin/env bash
# Three-invoice demo: resets the DEVELOPMENT database, seeds the labelled demo org and processes
#   A — clean PO-backed invoice      -> pending_approval
#   B — PO amount mismatch           -> exception_hold (amount_mismatch / price_variance)
#   C — duplicate of invoice A       -> exception_hold (duplicate_invoice)
# Requires Postgres + Redis running (make deps) and the worker/API for the UI walkthrough.
set -euo pipefail
cd "$(dirname "$0")/../backend"
uv run python -m ap_agent.demo.reset --yes
uv run alembic upgrade head
uv run python -m ap_agent.demo.seed --invoices three
echo
echo "Next: make api, make worker, make web -> http://localhost:3000"
echo "Walkthrough: docs/operations/DEMO_WALKTHROUGH.md"
