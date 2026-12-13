# Asterisk + LiveKit voice agent lab

Call a LiveKit voice agent from a softphone through a self-hosted Asterisk PBX, all on one Linux laptop. No phone number, carrier or cloud account needed, apart from a Sarvam API key for speech and language.

```
Softphone (ext 1001) --SIP--> Asterisk 22 :5070 --SIP trunk--> LiveKit SIP :5060 --> LiveKit server :7880 --> agent.py
```

**Audio:** G.722 (16 kHz wideband) end to end on the SIP side, with G.711 as fallback. LiveKit SIP doesn't accept Opus on SIP; inside the LiveKit room audio is Opus, and the agent resamples to 16 kHz for Sarvam STT.

**Scope:** Asterisk 22 LTS with PJSIP (should also work on Asterisk 20+). chan_sip is not supported; it was removed in Asterisk 21. Tested on Ubuntu 24.04, 8 GB RAM.

**Local testing only:** LiveKit runs in `--dev` mode with the public keys `devkey` / `secret`, and the softphone password is in plain text. Don't expose these ports to the internet.

## 1. Install the tools (once)

1. **Docker Engine and the Compose plugin:** follow https://docs.docker.com/engine/install/ubuntu/ then run `sudo usermod -aG docker $USER` and log out and back in. Check with `docker compose version`.
2. **LiveKit CLI:** `curl -sSL https://get.livekit.io/cli | bash`, then check with `lk --version`.
3. **Python tools:** `sudo apt install python3-venv python3-pip`
4. **A softphone with G.722:** Linphone (from linphone.org) is recommended because it supports G.722. Zoiper also works, but check G.722 is available in its audio codec settings.

Check nothing else is using the SIP ports (both commands should print nothing):

```bash
sudo ss -lunp | grep -E ':5060 |:5070 '
sudo ss -ltnp | grep -E ':7880 |:6379 '
```

## 2. Start Asterisk and LiveKit

```bash
cd asterisk-livekit-lab
docker compose build asterisk     # first time only: 15-30 minutes, compiles Asterisk 22
docker compose up -d
docker compose ps                 # all four services should be "running"
```

Check Asterisk loaded the config:

```bash
docker compose exec asterisk asterisk -rx "core show version"
docker compose exec asterisk asterisk -rx "pjsip show endpoints"   # shows 1001 and livekit
```

## 3. Create the LiveKit trunk and dispatch rule (once)

```bash
export LIVEKIT_URL=http://127.0.0.1:7880 LIVEKIT_API_KEY=devkey LIVEKIT_API_SECRET=secret
lk sip inbound create livekit/inbound-trunk.json
lk sip dispatch create livekit/dispatch-rule.json
lk sip inbound list && lk sip dispatch list
```

With `lk` 3.x, also run `export LIVEKIT_LEGACY_AUTH=1` first. Without it `lk` expects a LiveKit Cloud sign-in and fails with `no user is signed in`, even against a local server.

The trunk accepts calls to number `2000` from `127.0.0.1` (your Asterisk). The dispatch rule puts each caller in their own room (`call-...`) and sends the agent named `asterisk-agent`.

## 4. Run the agent

```bash
cd agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # then put your SARVAM_API_KEY in .env
python agent.py dev
```

Leave it running. It logs `registered worker` when connected to LiveKit.

## 5. Set up the softphone and call

Add a SIP account:

| Setting | Value |
|---|---|
| Username / extension | `1001` |
| Password | `lab-1001-pass` |
| Domain / server | `127.0.0.1:5070` |
| Transport | TCP for Linphone 6 (it has no usable UDP port while LiveKit SIP holds 5060); UDP works with softphones that open their own |
| STUN / ICE | Off |
| Audio codecs | G.722 enabled and first, then PCMU (G.711 µ-law) |

It should show as registered. Check from Asterisk with `asterisk -rx "pjsip show contacts"`.

**Use headphones.** With laptop speakers the microphone picks up the agent's voice, and the agent ends up answering itself.

**Dial `2000`.** The agent should greet you within a few seconds. Talk to it; hang up when done.

Confirm you got wideband audio, during the call:

```bash
docker compose exec asterisk asterisk -rx "core show channels verbose"
```

Both channels (`PJSIP/1001-...` and `PJSIP/livekit-...`) should show `g722`. If one shows `ulaw`, the softphone or LiveKit side fell back to G.711: check the softphone's codec order. `docker compose logs livekit-sip` also logs the negotiated codec.

## The demo business

The agent is the phone receptionist for The Copper Tiffin, a made-up South Indian restaurant in Bengaluru. It answers questions about hours, menu, prices, parking and allergies, books tables (saved to `agent/reservations.jsonl`), and transfers to the front desk. Everything it knows is in `agent/restaurant.py`; change that file to make it your own business.

## Keypad menu

Press keys on the softphone's keypad during a call. `1` starts a table booking, `2` gives the address and opening days, `0` transfers to the front desk (extension 1002), and any other key repeats the menu. A keypress cuts off whatever the agent is saying. The keys are handled in `agent.py` (`MENU_REPLIES`), not by the language model. Run the menu tests with `python -m unittest -v` from `agent/`.

## Transfer to an extension

Press `0`, or ask the agent to transfer you. The agent says "Transferring you now", LiveKit sends Asterisk a SIP REFER, and Asterisk rings the extension. The agent leaves the call. Only 1001 and 1002 are allowed.

The transfer target needs its own phone: register extension `1002` (password `lab-1002-pass`) on a second device, such as Linphone on a phone on the same Wi-Fi, with server `<laptop LAN IP>:5070` and G.722 enabled. If a firewall is on, allow your LAN to reach port 5070 and UDP 10000-10020.

Asterisk takes the caller before it rings the extension, so if nobody answers within 20 seconds the dialplan sends them back to the agent, which greets them again.

## Response time

Time from the caller finishing a sentence to the agent's audio starting: **0.83 s median** (range 0.73 to 1.24 s), measured on 13 December 2026 over 18 turns in 3 calls.

| Stage | Median (s) |
|---|---|
| Caller stops to agent audio starts | 0.83 |
| End of caller's turn detected | 0.50 |
| Final transcript | 0.29 |
| LLM first token | 0.19 |
| TTS first audio | 0.26 |

Setup: Ubuntu 24.04 laptop with 8 GB RAM, home internet; the caller was Linphone on a phone on the same Wi-Fi. Sarvam `saaras:v3-realtime` (STT), `sarvam-105b` (LLM) and `bulbul:v3` (TTS), with the restaurant prompt of about 2,700 characters.

How to read it:

- This is a small sample. An earlier 6-turn call with a shorter prompt measured 1.54 s, mostly from slower speech generation, so expect it to vary with the network and the provider.
- It is measured inside the agent, so it leaves out the delay through Asterisk and the softphone. The codec on the phone's leg was not recorded for these calls.
- The stages overlap, so they don't add up to the total.
- Only answers from the language model are counted, not the greeting or keypad replies. The greeting can take several seconds on the first call while the agent process starts.

The agent logs every turn to `agent/latency.jsonl`. Run `python latency.py` from `agent/` to summarise your own calls.

## Troubleshooting

Watch everything while you call:

```bash
docker compose logs -f livekit-sip                  # in one terminal
docker compose exec asterisk asterisk -rvvv         # in another; then type: pjsip set logger on
```

| Symptom | Likely cause | Check |
|---|---|---|
| Softphone won't register | Wrong server or password | Domain must be `127.0.0.1:5070`; `pjsip show endpoints` should list 1001 |
| Dialing 2000 fails at once | Asterisk can't reach LiveKit SIP | `docker compose ps`; `livekit-sip` logs should show an INVITE |
| LiveKit SIP rejects the call (404/403) | Trunk number or address mismatch | `lk sip inbound list`: number `2000`, allowed address `127.0.0.1` |
| Call connects, agent never joins | Agent name mismatch or agent not running | `agent_name` in `dispatch-rule.json` must equal `AGENT_NAME` (`asterisk-agent`); check the agent terminal |
| Agent joins but you hear nothing | Sarvam key or TTS error | Agent terminal shows the API error |
| Call works but sounds narrowband | G.711 negotiated instead of G.722 | `core show channels verbose`; put G.722 first in the softphone |
| One-way or no audio | Media ports blocked or overlapping | Asterisk uses 10000-10020, LiveKit SIP 10100-10150; `sudo ufw status` |

## Stop

```bash
docker compose down
```

## Next

- Warm transfer: brief the person before connecting the caller.
- FreePBX 17: the same trunk configured through FreePBX's Trunks and Inbound Routes screens.
