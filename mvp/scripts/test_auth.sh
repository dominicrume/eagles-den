#!/usr/bin/env bash
# Simple test script to register, login, set flags and run a live signal (demo_force)
set -euo pipefail
BASE=http://127.0.0.1:8000
USER=demo_user
PASS=password123

echo "Registering user $USER"
curl -sS -X POST $BASE/auth/register -H 'Content-Type: application/json' -d "{\"user_id\": \"$USER\", \"password\": \"$PASS\"}" | jq

echo "Logging in"
TOKEN=$(curl -sS -X POST $BASE/auth/login -H 'Content-Type: application/json' -d "{\"user_id\": \"$USER\", \"password\": \"$PASS\"}" | jq -r .access_token)
if [ -z "$TOKEN" ] || [ "$TOKEN" = "null" ]; then
  echo "Login failed"
  exit 1
fi

echo "Token: $TOKEN"

echo "Setting subscribed + execution_enabled for $USER"
curl -sS -X POST $BASE/auth/set_flags -H "Content-Type: application/json" -H "Authorization: Bearer $TOKEN" -d '{"subscribed": true, "execution_enabled": true}' | jq

echo "Running live signal (demo_force=true)"
curl -sS -X POST $BASE/signals/run -H 'Content-Type: application/json' -H "Authorization: Bearer $TOKEN" -d '{"symbol":"EURUSD","timeframe":"1H","account_equity":10000,"mode":"live","demo_force":true}' | jq
