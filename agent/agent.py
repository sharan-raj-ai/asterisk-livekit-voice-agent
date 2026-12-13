"""Phone agent for the Asterisk <-> LiveKit lab, using Sarvam for STT, LLM and TTS.

Run:  python agent.py dev
"""

import logging
import os

from dotenv import load_dotenv
from livekit import rtc
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    TurnHandlingOptions,
    cli,
)
from livekit.plugins import sarvam

load_dotenv()

logger = logging.getLogger("asterisk-agent")

# Must match "agent_name" in livekit/dispatch-rule.json.
AGENT_NAME = os.getenv("AGENT_NAME", "asterisk-agent")
LANGUAGE = os.getenv("AGENT_LANGUAGE", "en-IN")

# Keypad menu. Keys are matched in code, not by the LLM, so they behave the same every time.
MENU_REPLIES = {
    "1": "You chose sales. What would you like to know?",
    "2": "You chose support. What can I help you fix?",
    "0": "I can't transfer calls yet. Tell me what you need and I'll try to help.",
}
MENU_PROMPT = "Press 1 for sales, 2 for support, or just tell me what you need."
GREETING = f"Hello, thanks for calling. {MENU_PROMPT}"

server = AgentServer()


def dtmf_reply(digit: str) -> str:
    return MENU_REPLIES.get(digit, f"That key isn't on the menu. {MENU_PROMPT}")


def handle_dtmf(session: AgentSession, ev: rtc.SipDTMF) -> None:
    """Answer a keypress from the phone caller, cutting off whatever is being said."""
    participant = ev.participant
    if participant is None or participant.kind != rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
        return
    logger.info("DTMF digit received: %s", ev.digit)
    session.interrupt()
    session.say(dtmf_reply(ev.digit))


class FrontDesk(Agent):
    def __init__(self) -> None:
        super().__init__(
            instructions=(
                "You are the phone assistant for a demo company, answering calls that come "
                "through the company's Asterisk phone system. This is a voice call: reply in "
                "one or two short, plain sentences, with no lists, markdown or emojis. "
                "If you don't know something, say so briefly. "
                "You cannot transfer calls or connect the caller to anyone, so never say you are."
            ),
        )

    async def on_enter(self) -> None:
        self.session.say(GREETING)


@server.rtc_session(agent_name=AGENT_NAME)
async def entrypoint(ctx: JobContext) -> None:
    ctx.log_context_fields = {"room": ctx.room.name}

    session = AgentSession(
        # Sarvam's server-side voice activity detection decides when the caller
        # has finished speaking, so turn detection follows the STT.
        stt=sarvam.STTRealtime(language=LANGUAGE),
        llm=sarvam.LLM(model=os.getenv("SARVAM_LLM_MODEL", "sarvam-105b")),
        tts=sarvam.TTS(target_language_code=LANGUAGE),
        turn_handling=TurnHandlingOptions(turn_detection="stt"),
    )

    await session.start(agent=FrontDesk(), room=ctx.room)
    ctx.room.on("sip_dtmf_received", lambda ev: handle_dtmf(session, ev))


if __name__ == "__main__":
    cli.run_app(server)
