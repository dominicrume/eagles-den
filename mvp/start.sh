#!/usr/bin/env bash
# BAYE FX — one-command launch
# Usage: ./start.sh [--test]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo ""
echo "╔══════════════════════════════════╗"
echo "║        BAYE FX  v0.2.0          ║"
echo "╚══════════════════════════════════╝"
echo ""

# ── Virtual env ───────────────────────────────────────────────────────────────
if [ ! -d ".venv" ]; then
  echo "▶  Creating virtual environment…"
  python3 -m venv .venv
fi

source .venv/bin/activate

# ── Dependencies ──────────────────────────────────────────────────────────────
echo "▶  Installing dependencies…"
pip install -q --upgrade pip
pip install -q -r requirements.txt

# ── Optional: run tests first ─────────────────────────────────────────────────
if [[ "${1:-}" == "--test" ]]; then
  echo ""
  echo "▶  Running test suite…"
  pytest tests/ -q --tb=short
  echo ""
fi

# ── Launch ────────────────────────────────────────────────────────────────────
echo ""
echo "▶  Starting server at http://localhost:8000"
echo "   Open your browser — signals fire automatically."
echo "   Press Ctrl+C to stop."
echo ""

uvicorn app.main:app --reload --port 8000 --host 0.0.0.0
