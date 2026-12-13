#!/usr/bin/env bash
# Start the whole lab: containers, LiveKit trunk and dispatch rule, then the agent.
# Safe to run again. Ctrl+C stops the agent; "docker compose down" stops the rest.
set -euo pipefail
cd "$(dirname "$0")"

fail() { echo "start.sh: $*" >&2; exit 1; }

for tool in docker lk python3 curl; do
  command -v "$tool" >/dev/null || fail "'$tool' is not installed (README, step 1)"
done
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || fail "Python 3.11 or newer is needed"

[ -f agent/.env ] || cp agent/.env.example agent/.env
key_line=$(grep '^SARVAM_API_KEY=' agent/.env || true)
if [ -z "${key_line#SARVAM_API_KEY=}" ] || grep -qxF "$key_line" agent/.env.example; then
  fail "add your Sarvam API key to agent/.env, then run this again"
fi

echo "Starting Asterisk and LiveKit (the first run compiles Asterisk, which can take 30 minutes)"
docker compose up -d

# Public keys of the local --dev server, not real credentials.
export LIVEKIT_URL=http://127.0.0.1:7880 LIVEKIT_API_KEY=devkey LIVEKIT_API_SECRET=secret
export LIVEKIT_LEGACY_AUTH=1

for _ in $(seq 60); do
  curl -sf -m 2 "$LIVEKIT_URL" >/dev/null && break
  sleep 1
done
curl -sf -m 2 "$LIVEKIT_URL" >/dev/null || fail "LiveKit did not start; see: docker compose logs livekit"

# Redis keeps nothing on disk, so these are missing after "docker compose down".
trunks=$(lk sip inbound list) || fail "could not list SIP trunks"
grep -qF "Local Asterisk" <<<"$trunks" || lk sip inbound create livekit/inbound-trunk.json
rules=$(lk sip dispatch list) || fail "could not list dispatch rules"
grep -qF "Asterisk calls to agent" <<<"$rules" || lk sip dispatch create livekit/dispatch-rule.json

cd agent
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt

echo "Register your softphone, then dial 2000 (README, step 3)"
exec .venv/bin/python agent.py dev
