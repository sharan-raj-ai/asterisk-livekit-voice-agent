"""Ask the front desk, in private, whether they will take the call.

The caller's session is deaf during a transfer, so this listens to the front desk's track with its
own speech-to-text stream. The language model decides what the answer means; keys 1 and 2 also
work. Only a clear yes returns True.
"""

import asyncio
import json
import logging
import re

from livekit import rtc
from livekit.agents import AgentSession, JobContext, function_tool, llm, stt

logger = logging.getLogger("asterisk-agent")

ANSWER_TIMEOUT = 12.0  # seconds of waiting for the front desk before asking again
ATTEMPTS = 3
QUIET = 2.0  # an answer is over once they have been quiet this long
ASK_MESSAGE = "Okay. Is there anything I should tell the caller?"
ASK_AGAIN = "Can you take this call? Say yes or no, or press 1 for yes and 2 for no."

INSTRUCTIONS = """You are a restaurant's phone receptionist, speaking privately with a colleague at
the front desk before connecting a caller to them. You asked whether this is a good time.
Call accept_call only if they clearly agree to take the call now. Call decline_call if they cannot
or will not take it now, including "later", "give me ten minutes", being in a meeting, or telling you
what the caller should do instead. A plain "no" or "not possible" is a clear refusal: call
decline_call at once, without asking why or when. If you cannot tell, or they ask
about the caller, call neither and reply in one short sentence that ends by asking whether they can
take the call. The caller's need, as far as you know it: {reason}"""

MESSAGE_RULES = """A colleague's words may contain a message for a waiting caller: something the
caller should do, or what will happen next. Refusing is not a message, even with a reason. Call
report_message. "No, I am busy." false. "I am in a meeting." false. "Nothing, thanks." false.
"Try again at five." true. "No, she will ring you." true."""


# The agent speaks as "we". Calling the front desk "they" made the model swap who calls whom.
REPHRASE = """You are a restaurant's receptionist. A colleague told you something about the caller,
who is waiting. Now say it politely to that caller, speaking for the restaurant as "we" and "us".
In the colleague's words "them", "him", "her" or "they" mean the caller, so say "you". The
colleague's "I" becomes "we". Leave out a bare "no", which the caller has already heard. Add nothing
else: no new time, promise, reason or question. Reply with the sentence alone.
"Say I'll text her on Monday." -> We will text you on Monday.
"Tell him to send us a list." -> Please send us a list.
"Nope, she should try the website." -> Please try our website.
"They can pay cash if they like." -> You can pay in cash if you like.
"The chef is away, tell them that." -> Our chef is away at the moment."""

# Times and days a rewrite must not add.
NUMBER_WORDS = "one two three four five six seven eight nine ten eleven twelve".split()
DETAILS = re.compile(
    r"\d+|(?:mon|tues|wednes|thurs|fri|satur|sun)day|today|tomorrow|tonight", re.IGNORECASE
)


def _details(text: str) -> set[str]:
    for number, word in enumerate(NUMBER_WORDS, start=1):
        text = re.sub(rf"\b{word}\b", str(number), text, flags=re.IGNORECASE)
    return {d.lower() for d in DETAILS.findall(text)}


@function_tool
async def accept_call() -> None:
    """The colleague agrees to take the caller now."""


@function_tool
async def decline_call() -> None:
    """The colleague will not take the call now."""


@function_tool
async def report_message(has_message: bool) -> None:
    """Report whether the colleague's words hold a message for the caller.

    Args:
        has_message: The answer.
    """


async def interpret(model: llm.LLM, history: llm.ChatContext) -> tuple[bool | None, str]:
    """(True, "") to connect, (False, message or "") to decline, (None, reply) if unclear."""
    # A message can come a turn before the "no", so look at everything the colleague has said.
    said = " ".join(m.text_content for m in history.items if m.role == "user" and m.text_content)
    response = await model.chat(chat_ctx=history, tools=[accept_call, decline_call]).collect()
    calls = {call.name for call in response.tool_calls}
    if "decline_call" in calls:  # a refusal wins if the model somehow calls both
        # Asked as a question of its own: the model answers it more reliably that way.
        return False, await read_message(model, said)
    if "accept_call" in calls:
        return True, ""
    return None, response.text.strip()


async def rephrase(model: llm.LLM, said: str) -> str:
    """The colleague's message, put politely to the caller. Quotes them if that fails."""
    # Only their words go in: with the caller's request as well, the model invented offers.
    history = llm.ChatContext.empty()
    history.add_message(role="system", content=REPHRASE)
    history.add_message(role="user", content=said)
    try:
        response = await model.chat(chat_ctx=history, extra_kwargs={"temperature": 0.0}).collect()
        polite = response.text.strip()
    except Exception:
        logger.exception("could not rephrase the front desk's message")
        polite = ""
    if polite and not _details(polite) - _details(said):
        return polite
    return f'They asked me to pass this on: "{said}"'


async def read_message(model: llm.LLM, said: str) -> str:
    """The message in `said`, reworded for the caller, or "" if there is none."""
    history = llm.ChatContext.empty()
    history.add_message(role="system", content=MESSAGE_RULES)
    history.add_message(role="user", content=said)
    # A forced true or false at temperature 0: leaving the tool optional was wrong half the time.
    response = await model.chat(
        chat_ctx=history,
        tools=[report_message],
        tool_choice="required",
        extra_kwargs={"temperature": 0.0},
    ).collect()
    for call in response.tool_calls:
        if call.name == "report_message":
            if json.loads(call.arguments or "{}").get("has_message") is True:
                return await rephrase(model, said)
    return ""


async def _next_answer(heard: asyncio.Queue) -> tuple[str, str]:
    """The next whole answer: ("speech", all they said), ("key", digit), ("gone", "") or silence."""
    said: list[str] = []
    wait = ANSWER_TIMEOUT
    while True:
        try:
            kind, value = await asyncio.wait_for(heard.get(), wait)
        except TimeoutError:
            return ("speech", " ".join(said)) if said else ("silence", "")
        if kind in ("key", "gone"):
            return kind, value
        if kind == "speech":
            said.append(value)
        wait = QUIET  # they are talking: wait until they stop


def _discard_speech(heard: asyncio.Queue) -> None:
    """Drop what was picked up while the agent was talking, such as its own echo."""
    for item in [heard.get_nowait() for _ in range(heard.qsize())]:
        if item[0] in ("key", "gone"):
            heard.put_nowait(item)


async def _transcribe(recognizer: stt.STT, track: rtc.Track, heard: asyncio.Queue) -> None:
    """Put each finished sentence from `track` on the queue."""
    audio = rtc.AudioStream(track, sample_rate=16000, num_channels=1)
    try:
        async with recognizer.stream() as stream:

            async def feed() -> None:
                async for event in audio:
                    stream.push_frame(event.frame)

            feeding = asyncio.create_task(feed())
            try:
                async for event in stream:
                    if event.type in (
                        stt.SpeechEventType.START_OF_SPEECH,
                        stt.SpeechEventType.INTERIM_TRANSCRIPT,
                    ):
                        heard.put_nowait(("speaking", ""))
                    elif event.type == stt.SpeechEventType.FINAL_TRANSCRIPT:
                        text = event.alternatives[0].text.strip()
                        if text:
                            heard.put_nowait(("speech", text))
            finally:
                feeding.cancel()
    finally:
        await audio.aclose()


async def _desk_track(ctx: JobContext, desk: str) -> rtc.Track | None:
    # Just after they answer, the participant and then the audio can each take a moment to show up.
    for _ in range(50):
        participant = ctx.room.remote_participants.get(desk)
        for publication in participant.track_publications.values() if participant else ():
            if publication.track is not None:
                return publication.track
        await asyncio.sleep(0.1)
    logger.warning("no audio from %s: only keys 1 and 2 can answer", desk)
    return None


async def _ask_message(session: AgentSession, heard: asyncio.Queue) -> str:
    """They said no without a message: give them a chance to add one."""
    await session.say(ASK_MESSAGE, allow_interruptions=False, add_to_chat_ctx=False)
    _discard_speech(heard)
    kind, value = await _next_answer(heard)
    if kind != "speech":
        return ""
    logger.info("front desk said: %s", value)
    try:
        return await read_message(session.llm, value)
    except Exception:
        logger.exception("could not read the front desk's message")
        return ""


async def ask(
    session: AgentSession, ctx: JobContext, desk: str, caller: str, reason: str
) -> tuple[bool, str]:
    """Brief the front desk and wait for their answer: (accepted, message for the caller)."""
    heard: asyncio.Queue = asyncio.Queue()

    def on_key(event: rtc.SipDTMF) -> None:
        if event.participant and event.participant.identity == desk:
            heard.put_nowait(("key", event.digit))

    def on_left(participant: rtc.RemoteParticipant) -> None:
        if participant.identity in (desk, caller):
            heard.put_nowait(("gone", ""))

    ctx.room.on("sip_dtmf_received", on_key)
    ctx.room.on("participant_disconnected", on_left)
    listening = None
    try:
        track = await _desk_track(ctx, desk)
        if track is not None:
            listening = asyncio.create_task(_transcribe(session.stt, track, heard))
        history = llm.ChatContext.empty()
        history.add_message(role="system", content=INSTRUCTIONS.format(reason=reason or "not given"))
        need = f" {reason}" if reason else ""
        line = f"I have a caller on the line.{need} Is this a good time to connect you?"
        for _ in range(ATTEMPTS):
            await session.say(line, allow_interruptions=False, add_to_chat_ctx=False)
            history.add_message(role="assistant", content=line)
            _discard_speech(heard)
            kind, value = await _next_answer(heard)
            if kind == "gone":
                break
            if kind == "key" and value in ("1", "2"):
                if value == "1":
                    return True, ""
                return False, await _ask_message(session, heard)
            if kind != "speech":
                line = ASK_AGAIN
                continue
            logger.info("front desk said: %s", value)
            history.add_message(role="user", content=value)
            try:
                verdict, text = await interpret(session.llm, history)
            except Exception:
                logger.exception("could not interpret the front desk's answer")
                verdict, text = None, ""
            logger.info("front desk answer read as %s", {True: "yes", False: "no"}.get(verdict, "unclear"))
            if verdict is None:
                line = text or ASK_AGAIN
                continue
            if verdict is False and not text:
                text = await _ask_message(session, heard)
            return verdict, "" if verdict else text
        return False, ""
    finally:
        ctx.room.off("sip_dtmf_received", on_key)
        ctx.room.off("participant_disconnected", on_left)
        if listening is not None:
            listening.cancel()
