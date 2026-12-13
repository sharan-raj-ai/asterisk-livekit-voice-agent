# Asterisk + LiveKit voice agent

[![tests](https://github.com/sharan-raj-ai/asterisk-livekit-voice-agent/actions/workflows/test.yml/badge.svg)](https://github.com/sharan-raj-ai/asterisk-livekit-voice-agent/actions/workflows/test.yml)

Call a [LiveKit](https://docs.livekit.io/agents/) voice agent from a softphone through a self-hosted **Asterisk** PBX, on one Linux laptop.

Asterisk, LiveKit server and LiveKit SIP all run on your own machine, so you can follow a call through every hop. The repo covers the Asterisk side (`pjsip.conf`, dialplan, endpoint matching), keypad input, transfers and measured response times. No phone number or carrier is needed, only a [Sarvam](https://www.sarvam.ai/) API key for speech and language.

**Warm transfer on a self-hosted server.** LiveKit's prebuilt `WarmTransferTask` needs `MoveParticipant`, which is only available on LiveKit Cloud. This repo does the handover in a single room instead: Asterisk rings the front desk, who can accept, refuse or leave a message by voice. [How it works](#keypad-and-transfer)

The demo agent is the phone receptionist of a made-up restaurant. It answers questions, books tables, takes keypad input and transfers the caller to another extension.

## Architecture

![Softphone 1001 calls Asterisk 22 over SIP with G.722. Asterisk passes the call to LiveKit SIP, which joins it to a LiveKit room where agent.py listens and speaks. On a transfer, LiveKit SIP sends Asterisk a SIP INVITE (warm) or a SIP REFER (cold) and Asterisk rings extension 1002.](docs/architecture.svg)

## Scope and versions

| Component | Tested version |
|---|---|
| Asterisk (PJSIP) | 22.12.0 LTS, built from source |
| LiveKit server | 1.14.0 |
| LiveKit SIP | 1.28.0 |
| LiveKit Agents, Python | 1.9.2 |
| `lk` CLI | 3.0.1 |
| Softphone | Linphone 6.2.5 |
| OS | Ubuntu 24.04, 8 GB RAM |

It should also work with Asterisk 20 or later using PJSIP. `chan_sip` isn't supported; it was removed in Asterisk 21. FreePBX hasn't been tested. Linux only, because the containers use host networking.

> **For local testing only.** LiveKit runs in `--dev` mode with its public development keys, the softphone passwords are in plain text, and Asterisk listens on all interfaces. Don't expose these ports to the internet.

## Quick start

### 1. Install the tools

1. [Docker Engine and the Compose plugin](https://docs.docker.com/engine/install/ubuntu/), then `sudo usermod -aG docker $USER` and log in again.
2. LiveKit CLI: `curl -sSL https://get.livekit.io/cli | bash`
3. Python 3.11 or newer: `sudo apt install python3-venv python3-pip`. Ubuntu 22.04 ships 3.10, which is too old.
4. A softphone with G.722, such as [Linphone](https://www.linphone.org/). Its AppImage may need `sudo apt install libfuse2t64`.

These should print nothing, or another program is using a port:

```bash
sudo ss -lunp | grep -E ':5060 |:5070 '
sudo ss -ltnp | grep -E ':7880 |:6379 '
```

### 2. Start everything

```bash
git clone https://github.com/sharan-raj-ai/asterisk-livekit-voice-agent.git
cd asterisk-livekit-voice-agent
cp agent/.env.example agent/.env   # then add your SARVAM_API_KEY
./start.sh
```

`start.sh` starts the containers, creates the LiveKit trunk and dispatch rule if they're missing, installs the Python packages and runs the agent. The first run compiles Asterisk, which can take 30 minutes. Wait for `registered worker`. It's safe to run again.

The trunk accepts calls to `2000` from `127.0.0.1`. The dispatch rule puts each caller in their own room and sends the agent named `asterisk-agent`.

### 3. Register the softphone and call

Add a third-party SIP account:

| Setting | Value |
|---|---|
| Username | `1001` |
| Password | `lab-1001-pass` |
| Domain | `127.0.0.1:5070` |
| Transport | TCP |
| STUN / ICE | Off |
| Audio codecs | G.722 on |

**Use headphones**, or the microphone picks up the agent and it answers itself. **Dial `2000`.**

To check for wideband audio, run this during the call. Both channels should show `g722`:

```bash
docker compose exec asterisk asterisk -rx "core show channels verbose"
```

## Keypad and transfer

| Key | What happens |
|---|---|
| `1` | Starts a table booking |
| `2` | Gives the address and opening days |
| `0` | Transfers to the front desk, extension `1002` |
| other | Repeats the menu |

Keys are handled in `agent.py` (`MENU_REPLIES`), not by the language model, and cut off whatever the agent is saying. You can also ask to be transferred.

The default is a **warm transfer**. The agent asks the caller to hold and rings `1002` into the same LiveKit room. It tells the person who answers why the caller needs help and asks whether now is a good time. If they agree, it connects the two and stays silent. If they refuse, it asks for a message if they didn't give one, hangs them up, tells the caller, including the message, and carries on. The caller hears hold music while the front desk decides. The agent stops sending the caller's audio to speech-to-text, so nothing can trigger it. If nobody answers, it apologises and carries on with the call. When either person hangs up, the call ends.

They can answer by voice, or press `1` for yes and `2` for no. A separate speech-to-text stream listens to them, and the language model decides yes or no and whether there is a message. It then rewords the message politely, speaking for the restaurant and seeing only the front desk's words. If a rewrite adds a time or day, the caller hears a quote instead. Only a clear yes connects: after three unclear or silent attempts, the call stays with the agent.

During the briefing, the caller hears neither the agent nor the front desk: only the front desk may subscribe to the agent's track, and the server stops the audio between the two people. LiveKit's [`WarmTransferTask`](https://docs.livekit.io/agents/prebuilt/tasks/warm-transfer/) uses a second room and `MoveParticipant`, which only LiveKit Cloud has. This one works in a single room on a self-hosted server.

Set `TRANSFER_MODE=cold` in `agent/.env` for a **cold transfer** instead: LiveKit sends Asterisk a SIP REFER and the agent leaves the call. Either way, the agent can only transfer to `1002`.

To test it, register `1002` (password `lab-1002-pass`) on a second device, such as Linphone on a phone on the same Wi-Fi, with domain `<laptop LAN IP>:5070` and transport TCP. If a firewall is on, allow your LAN to reach port 5070 and UDP 10000-10020.

In cold mode, Asterisk takes the caller before it rings the extension, so if nobody answers within 20 seconds the dialplan sends them back to the agent, which greets them again. The agent still logs that transfer as successful.

## Make it your own

Everything the receptionist knows is in [`agent/restaurant.py`](agent/restaurant.py). Bookings are saved to `agent/reservations.jsonl`, up to 60 seats at a time, with each party seated for 90 minutes.

| Path | What it is |
|---|---|
| `start.sh` | Starts the containers and the agent |
| `asterisk/config/pjsip.conf` | Transports, softphone extensions, LiveKit trunk |
| `asterisk/config/extensions.conf` | Dialplan, including transfer fallback |
| `livekit/` | Inbound trunk and dispatch rule |
| `agent/agent.py` | The agent: session, keypad, transfer and booking tools |
| `agent/handoff.py` | Warm transfer |
| `agent/consult.py` | Asks the front desk whether to connect |
| `agent/latency.py` | Per-turn response-time log and summary |

Tests: `python -m unittest -v` from `agent/`.

## Design notes

**G.722, not Opus.** G.722 carries 16 kHz audio. LiveKit's [supported SIP codecs](https://docs.livekit.io/reference/telephony/codecs-negotiation/) are G.711 and G.722, so Opus can't be used on the SIP leg. LiveKit picks G.722 whenever it's offered, but every leg needs it: keep it first in Asterisk and switched on in each softphone, or that leg drops to 8 kHz. Inside the LiveKit room the audio is Opus.

**Ports.** Both SIP servers run on one machine, so Asterisk uses 5070 and LiveKit SIP keeps 5060. Media ports don't overlap: Asterisk 10000-10020, LiveKit SIP 10100-10150.

**Endpoint matching.** The softphone and LiveKit SIP both reach Asterisk from `127.0.0.1`, so `endpoint_identifier_order=username,ip` matches the softphone by username first and LiveKit by address.

**TCP for softphones.** Linphone 6 couldn't register over UDP on this setup, with LiveKit SIP already holding 5060. Asterisk listens on both UDP and TCP on 5070.

**Host networking.** It avoids Docker's UDP port mapping, which causes trouble for SIP and RTP.

**Dates.** The prompt lists the next two weeks by name and date. Without that, the model booked the wrong day for "Tuesday".

## Response time

Time from the caller finishing a sentence to the agent's audio starting: **0.80 s median** over 28 turns in 9 calls on 13 December 2026. 27 turns took 0.73 to 1.24 s; one took 10.4 s because the final transcript arrived 9.7 s late.

| Stage | Median (s) |
|---|---|
| Caller stops to agent audio starts | 0.80 |
| End of caller's turn detected | 0.50 |
| Final transcript | 0.29 |
| LLM first token | 0.19 |
| TTS first audio | 0.26 |

Setup: the laptop above on home internet; the caller used Linphone. Sarvam `saaras:v3-realtime`, `sarvam-105b` and `bulbul:v3`, with a prompt of about 2,700 to 3,400 characters, which grew when warm transfer was added.

- This is a small sample. An earlier 6-turn call with a much shorter prompt measured 1.54 s, mostly from slower speech generation, so expect variation with the network and provider.
- It's measured inside the agent, so it leaves out the delay through Asterisk and the softphone. The codec on the phone's leg wasn't recorded for these calls.
- The stages overlap, so they don't add up to the total.
- Only answers from the language model count, not the greeting or keypad replies. The first greeting can take several seconds while the agent process starts.

The agent logs each turn to `agent/latency.jsonl`; `python latency.py` summarises it.

## Troubleshooting

```bash
docker compose logs -f livekit-sip                  # in one terminal
docker compose exec asterisk asterisk -rvvv         # in another; then: pjsip set logger on
```

| Symptom | Likely cause and check |
|---|---|
| Softphone shows `IOError` | Transport set to TLS. Use TCP |
| Softphone shows an error and nothing reaches Asterisk | No UDP port open. Use TCP |
| `lk` says `no user is signed in` when run by hand | `export LIVEKIT_LEGACY_AUTH=1` |
| `doesn't match any Dispatch Rules` in `livekit-sip` logs | Run `./start.sh` again; it recreates the trunk and dispatch rule |
| Call connects, agent never joins | Agent not running, or `agent_name` in `dispatch-rule.json` differs from `AGENT_NAME` |
| Call rings and is never answered; `docker compose logs livekit` shows `no servers available` | The machine is too busy, so LiveKit passed over the agent. Close heavy programs and call again |
| Agent joins but you hear nothing | Check the agent terminal for a Sarvam error |
| Agent answers itself | Use headphones |
| Sounds narrowband | `core show channels verbose` shows `ulaw`: turn G.722 on in the softphone |
| Speech cut into fragments from a phone | Check its Wi-Fi, and keep the screen on and the app in front |
| Gaps in the agent's voice; log says `slow audio generation` | Speech audio is arriving slower than it plays |
| `adaptive interruption disabled` in the agent log | Expected with a local server; it falls back to voice activity detection |

## Stop

```bash
docker compose down
```

## Roadmap

- Outbound calls
- FreePBX 17

## Licence

[Apache-2.0](LICENSE)
