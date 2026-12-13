"""Warm transfer: bring the front desk into the caller's room, brief them in private, step back.

LiveKit's WarmTransferTask needs MoveParticipant, which only LiveKit Cloud has. This dials the
second phone straight into the caller's room instead, so it works on a self-hosted server.
For the briefing, only the front desk may subscribe to the agent's voice, and the server stops the
audio between the caller and the front desk. Both are restored before the agent steps back.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from livekit import api, rtc
from livekit.agents import AgentSession, BuiltinAudioClip, JobContext
from livekit.agents.utils.audio import audio_frames_from_file

import consult

logger = logging.getLogger("asterisk-agent")

FRONT_DESK = "front-desk"
FAILED = "Sorry, I couldn't connect you to the front desk. I'm still here to help."
DECLINED = "Sorry, the front desk can't take your call right now."


async def _join_audio(ctx: JobContext, caller: str, joined: bool) -> None:
    """Let the caller and the front desk hear each other, or stop them."""
    for listener, speaker in ((caller, FRONT_DESK), (FRONT_DESK, caller)):
        participant = ctx.room.remote_participants.get(speaker)
        tracks = list(participant.track_publications) if participant else []
        if tracks:
            await ctx.api.room.update_subscriptions(
                api.UpdateSubscriptionsRequest(
                    room=ctx.room.name, identity=listener, track_sids=tracks, subscribe=joined
                )
            )


@contextlib.asynccontextmanager
async def _hold_music(me: rtc.LocalParticipant) -> AsyncIterator[str | None]:
    """Publish looping music on a track of its own. Yields its id, or None if it could not start."""
    publication = playing = None
    try:
        try:
            source = rtc.AudioSource(48000, 1)
            track = rtc.LocalAudioTrack.create_audio_track("hold-music", source)
            publication = await me.publish_track(track)

            async def play() -> None:
                while True:
                    path = BuiltinAudioClip.HOLD_MUSIC.path()
                    async for frame in audio_frames_from_file(path, sample_rate=48000):
                        await source.capture_frame(frame)

            playing = asyncio.create_task(play())
        except Exception:
            logger.exception("no hold music")
        yield publication.sid if publication else None
    finally:
        if playing:
            playing.cancel()
        if publication:
            with contextlib.suppress(Exception):
                await me.unpublish_track(publication.sid)


async def _consult_in_private(
    session: AgentSession, ctx: JobContext, caller: str, reason: str
) -> tuple[bool, str]:
    """Ask the front desk so that the caller hears neither side. Hangs them up unless they accept."""
    me = ctx.room.local_participant

    def allow(**tracks: list[str]) -> None:
        me.set_track_subscription_permissions(
            allow_all_participants=False,
            participant_permissions=[
                rtc.ParticipantTrackPermission(participant_identity=who, allowed_track_sids=sids)
                for who, sids in ((FRONT_DESK, tracks.get("desk")), (caller, tracks.get("caller")))
                if sids
            ],
        )

    accepted, message = False, ""
    voice = list(me.track_publications)
    allow()  # nobody, while the music track is being set up
    try:
        async with _hold_music(me) as music:
            # The front desk hears the agent's voice; the caller hears only the music.
            allow(desk=voice, caller=[music] if music else [])
            try:
                # Their microphone track can arrive a moment after they answer.
                for _ in range(20):
                    desk = ctx.room.remote_participants.get(FRONT_DESK)
                    if desk and desk.track_publications:
                        break
                    await asyncio.sleep(0.1)
                await _join_audio(ctx, caller, False)
                accepted, message = await consult.ask(
                    session, ctx, FRONT_DESK, caller, reason
                )
                if accepted:
                    await session.say(
                        "Thank you, connecting you now.",
                        allow_interruptions=False,
                        add_to_chat_ctx=False,
                    )
            finally:
                # Remove a front desk that did not accept before the audio is joined again.
                if not accepted and FRONT_DESK in ctx.room.remote_participants:
                    await ctx.api.room.remove_participant(
                        api.RoomParticipantIdentity(room=ctx.room.name, identity=FRONT_DESK)
                    )
    finally:
        me.set_track_subscription_permissions(allow_all_participants=True)
        if accepted:
            await _join_audio(ctx, caller, True)
    return accepted, message


async def _remember_refusal(session: AgentSession, message: str) -> None:
    """Put what happened in the agent's instructions. From the history alone it lost the message."""
    passed_on = f'You passed their message to the caller: "{message}"' if message else (
        "They left no message."
    )
    note = (
        "On this call you asked the front desk, and they could not take it. "
        f"{passed_on} If the caller asks what the front desk said, tell them exactly that."
    )
    agent = session.current_agent
    await agent.update_instructions(f"{agent.instructions}\n{note}")


async def warm_transfer(
    session: AgentSession,
    ctx: JobContext,
    caller: rtc.RemoteParticipant,
    number: str,
    *,
    asterisk: str,
    reason: str = "",
) -> bool:
    """Ring `number` into this room. True once someone agrees to take the call and is connected."""
    if not session.input.audio_enabled:  # already ringing, or already handed over
        return False

    answered = False

    def on_left(participant: rtc.RemoteParticipant) -> None:
        # If the caller leaves, or either side hangs up after connecting, end the whole call.
        # A front desk leg that fails while ringing must not take the caller with it.
        if participant.identity == caller.identity or (
            answered and participant.identity == FRONT_DESK
        ):
            ctx.delete_room()

    async def give_up(line: str = FAILED) -> bool:
        ctx.room.off("participant_disconnected", on_left)
        if caller.identity in ctx.room.remote_participants:
            session.input.set_audio_enabled(True)
            await session.say(line)
        return False

    # Stop sending the caller's audio to speech-to-text, so nothing can trigger the agent.
    session.input.set_audio_enabled(False)
    ctx.room.on("participant_disconnected", on_left)
    try:
        await session.say("Please hold while I check if they can take your call.", allow_interruptions=False)
        await ctx.api.sip.create_sip_participant(
            api.CreateSIPParticipantRequest(
                room_name=ctx.room.name,
                participant_identity=FRONT_DESK,
                sip_call_to=number,
                sip_number="2000",
                play_dialtone=True,
                wait_until_answered=True,
                trunk=api.SIPOutboundConfig(
                    hostname=asterisk, transport=api.SIPTransport.SIP_TRANSPORT_UDP
                ),
            )
        )
    except Exception:
        logger.exception("warm transfer to %s failed", number)
        return await give_up()

    logger.info("front desk answered; asking them in private")
    try:
        accepted, message = await _consult_in_private(session, ctx, caller.identity, reason.strip())
    except Exception:
        logger.exception("could not consult the front desk")
        return await give_up()

    remaining = ctx.room.remote_participants
    if not accepted:
        logger.info("front desk did not accept")
        await _remember_refusal(session, message)
        relay = f" {message}" if message else ""
        return await give_up(f"{DECLINED}{relay} How else can I help?")
    if FRONT_DESK not in remaining or caller.identity not in remaining:
        return await give_up()
    answered = True
    logger.info("caller and front desk connected; agent stepping back")
    return True
