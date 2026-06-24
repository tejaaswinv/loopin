#!/usr/bin/env bash
set -euo pipefail

BASE_URL=${BASE_URL:-http://localhost:8000}

echo "Creating LoopIn demo user..."
USER_JSON=$(curl -sS -X POST "$BASE_URL/api/users" \
  -H "Content-Type: application/json" \
  -d '{"display_name":"Teja"}')
USER_ID=$(python -c 'import json,sys; print(json.load(sys.stdin)["user_id"])' <<< "$USER_JSON")
echo "$USER_JSON"

echo "Creating LoopIn Bridge..."
BRIDGE_JSON=$(curl -sS -X POST "$BASE_URL/api/bridges" \
  -H "Content-Type: application/json" \
  -d "{\"name\":\"PyCon Hackathon Team\",\"owner_user_id\":\"$USER_ID\"}")
BRIDGE_CODE=$(python -c 'import json,sys; print(json.load(sys.stdin)["room_code"])' <<< "$BRIDGE_JSON")
echo "$BRIDGE_JSON"

echo "Authorizing Telegram handle..."
HANDLE_JSON=$(curl -sS -X POST "$BASE_URL/api/users/$USER_ID/handles" \
  -H "Content-Type: application/json" \
  -d '{"platform":"telegram","handle_label":"@teja"}')
HANDLE_ID=$(python -c 'import json,sys; print(json.load(sys.stdin)["handle_id"])' <<< "$HANDLE_JSON")
echo "$HANDLE_JSON"

echo "Registering WhatsApp native group connection..."
curl -sS -X POST "$BASE_URL/api/bridges/$BRIDGE_CODE/connect-group" \
  -H "Content-Type: application/json" \
  -d "{\"platform\":\"whatsapp\",\"group_label\":\"Hackathon WhatsApp Group\",\"invite_link\":\"https://chat.whatsapp.com/example\",\"via_handle_id\":\"$HANDLE_ID\"}" | python -m json.tool

echo "Relaying a Telegram message through the LoopIn protocol..."
curl -sS -X POST "$BASE_URL/api/protocol/relay" \
  -H "Content-Type: application/json" \
  -d "{\"bridge_code\":\"$BRIDGE_CODE\",\"source_platform\":\"telegram\",\"source_group_id\":\"telegram-group-1\",\"source_user_handle\":\"$HANDLE_ID\",\"sender_name\":\"Teja\",\"content\":\"Hello from Telegram to the bridge\"}" | python -m json.tool

echo "Bridge code: $BRIDGE_CODE"
echo "Telegram group command: /loopin connect $BRIDGE_CODE"
