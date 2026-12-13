"""Phone agent for the Asterisk <-> LiveKit lab, using Sarvam for STT, LLM and TTS.

Run:  python agent.py dev
"""

import asyncio
import logging
import os
from collections.abc import Callable

from dotenv import load_dotenv
from livekit import api, rtc
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    TurnHandlingOptions,
    cli,
    function_tool,
    get_job_context,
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
}
MENU_PROMPT = "Press 1 for sales, 2 for support, 0 for reception, or just tell me what you need."
GREETING = f"Hello, thanks for calling. {MENU_PROMPT}"

# Extensions the agent may transfer to. Anything else is refused.
ALLOWED_EXTENSIONS = ("1001", "1002")
RECEPTION_EXTENSION = "1002"
ASTERISK_SIP = os.getenv("ASTERISK_SIP", "127.0.0.1:5070")

server = AgentServer()


def dtmf_reply(digit: str) -> str:
    return MENU_REPLIES.get(digit, f"That key isn't on the menu. {MENU_PROMPT}")


async def transfer_caller(session: AgentSession, ctx: JobContext, extension: str) -> bool:
    """Cold transfer: LiveKit sends Asterisk a SIP REFER and the caller leaves the room."""
    caller = next(
        (
            p
            for p in ctx.room.remote_participants.values()
            if p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP
        ),
        None,
    )
    if extension not in ALLOWED_EXTENSIONS or caller is None:
        logger.warning("transfer to %s refused (caller present: %s)", extension, caller is not None)
        return False

    await session.say("Transferring you now.", allow_interruptions=False)
    try:
        await ctx.api.sip.transfer_sip_participant(
            api.TransferSIPParticipantRequest(
                room_name=ctx.room.name,
                participant_identity=caller.identity,
                transfer_to=f"sip:{extension}@{ASTERISK_SIP}",
            )
        )
    except Exception:
        logger.exception("transfer to %s failed", extension)
        await session.say("Sorry, I couldn't transfer you. I'm still here to help.")
        return False
    logger.info("caller transferred to %s", extension)
    return True


def handle_dtmf(
    session: AgentSession, ev: rtc.SipDTMF, transfer: Callable[[str], None]
) -> None:
    """Answer a keypress from the phone caller, cutting off whatever is being said."""
    participant = ev.participant
    if participant is None or participant.kind != rtc.ParticipantKind.PARTICIPANT_KIND_SIP:
        return
    logger.info("DTMF digit received: %s", ev.digit)
    session.interrupt()
    if ev.digit == "0":
        transfer(RECEPTION_EXTENSION)
    else:
        session.say(dtmf_reply(ev.digit))


class FrontDesk(Agent):
    def __init__(self) -> None:
        super().__init__(
            instructions=(
                "You are the phone assistant for a demo company, answering calls that come "
                "through the company's Asterisk phone system. This is a voice call: reply in "
                "one or two short, plain sentences, with no lists, markdown or emojis. "
                "If you don't know something, say so briefly. "
                "If the caller asks for a person, reception or an extension, call "
                "transfer_to_extension. Reception is extension 1002. Never say you are "
                "transferring them without calling it."
            ),
        )

    @function_tool
    async def transfer_to_extension(self, extension: str) -> str | None:
        """Transfer the caller to an office phone. Only call this when the caller asks to be
        transferred or to speak to a person.

        Args:
            extension: "1002" for reception, or "1001".
        """
        if extension not in ALLOWED_EXTENSIONS:
            return f"Not transferred. Only these extensions exist: {', '.join(ALLOWED_EXTENSIONS)}."
        await transfer_caller(self.session, get_job_context(), extension)
        return None  # the caller has either left, or has already been told it failed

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
    transfers: set[asyncio.Task] = set()

    def start_transfer(extension: str) -> None:
        if transfers:  # a second keypress while one is already ringing
            return
        task = asyncio.create_task(transfer_caller(session, ctx, extension))
        transfers.add(task)
        task.add_done_callback(transfers.discard)

    ctx.room.on("sip_dtmf_received", lambda ev: handle_dtmf(session, ev, start_transfer))


if __name__ == "__main__":
    cli.run_app(server)
