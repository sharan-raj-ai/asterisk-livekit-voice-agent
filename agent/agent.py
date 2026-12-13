"""Phone agent for the Asterisk <-> LiveKit lab, using Sarvam for STT, LLM and TTS.

Run:  python agent.py dev
"""

import logging
import os

from dotenv import load_dotenv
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

server = AgentServer()


class FrontDesk(Agent):
    def __init__(self) -> None:
        super().__init__(
            instructions=(
                "You are the phone assistant for a demo company, answering calls that come "
                "through the company's Asterisk phone system. This is a voice call: reply in "
                "one or two short, plain sentences, with no lists, markdown or emojis. "
                "If you don't know something, say so briefly."
            ),
        )

    async def on_enter(self) -> None:
        self.session.generate_reply(
            instructions="Greet the caller briefly and ask how you can help."
        )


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


if __name__ == "__main__":
    cli.run_app(server)
