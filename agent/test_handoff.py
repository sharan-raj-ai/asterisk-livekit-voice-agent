"""Warm transfer tests.  Run:  python -m unittest -v"""

import contextlib
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from livekit import api

import handoff


def setup():
    session = MagicMock()
    session.say = AsyncMock()
    session.current_agent.instructions = "Be helpful."
    session.current_agent.update_instructions = AsyncMock()
    session.input.audio_enabled = True
    session.input.set_audio_enabled.side_effect = lambda on: setattr(
        session.input, "audio_enabled", on
    )
    caller = MagicMock(identity="sip_1001")
    ctx = MagicMock()
    ctx.room.name = "call-test"
    ctx.room.remote_participants = {caller.identity: caller}
    caller.track_publications = {"TR_caller": None}
    ctx.api.room.update_subscriptions = AsyncMock()
    ctx.api.room.remove_participant = AsyncMock()

    async def answer(*args, **kwargs):
        ctx.room.remote_participants[handoff.FRONT_DESK] = MagicMock(
            track_publications={"TR_desk": None}
        )

    ctx.api.sip.create_sip_participant = AsyncMock(side_effect=answer)
    return session, ctx, caller


async def transfer(session, ctx, caller, **kw):
    return await handoff.warm_transfer(
        session, ctx, caller, "8002", asterisk="127.0.0.1:5070", **kw
    )


def hang_up(ctx, identity):
    for event, callback in (c.args for c in ctx.room.on.call_args_list):
        if event == "participant_disconnected":
            callback(MagicMock(identity=identity))


class WarmTransfer(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # What the front desk says is tested in test_consult.py. Here they accept.
        patcher = patch.object(handoff.consult, "ask", AsyncMock(return_value=(True, "")))
        self.ask = patcher.start()
        self.addCleanup(patcher.stop)

        @contextlib.asynccontextmanager
        async def music(me):
            yield "TR_music"

        music_patcher = patch.object(handoff, "_hold_music", music)
        music_patcher.start()
        self.addCleanup(music_patcher.stop)

    async def test_answered_call_introduces_and_stops_listening(self):
        session, ctx, caller = setup()
        self.assertTrue(await transfer(session, ctx, caller, reason="They want a party of 14."))
        request = ctx.api.sip.create_sip_participant.call_args.args[0]
        self.assertEqual((request.room_name, request.sip_call_to), ("call-test", "8002"))
        self.assertTrue(request.wait_until_answered)
        self.assertEqual(self.ask.call_args.args[-1], "They want a party of 14.")
        self.assertFalse(session.input.audio_enabled)

    async def test_dial_request_gets_through_the_real_sdk(self):
        # Only the network call is faked, so the SDK's own request handling runs.
        session, ctx, caller = setup()
        async with api.LiveKitAPI("http://127.0.0.1:7880", "devkey", "secret" * 6) as lkapi:
            lkapi.sip._client.request = AsyncMock(side_effect=ctx.api.sip.create_sip_participant.side_effect)
            lkapi.room.update_subscriptions = AsyncMock()
            ctx.api = lkapi
            self.assertTrue(await transfer(session, ctx, caller))
            sent = lkapi.sip._client.request.call_args.args[2]
        self.assertEqual((sent.trunk.hostname, sent.sip_call_to), ("127.0.0.1:5070", "8002"))

    async def test_only_the_front_desk_hears_the_briefing(self):
        session, ctx, caller = setup()
        steps = []
        permissions = ctx.room.local_participant.set_track_subscription_permissions
        permissions.side_effect = lambda **kw: steps.append(
            ("agent heard by all", kw["allow_all_participants"])
        )
        ctx.api.room.update_subscriptions.side_effect = lambda r: steps.append(
            (f"{r.identity} hears {r.track_sids[0]}", r.subscribe)
        )
        session.say.side_effect = lambda text, **kw: steps.append(("say", text[:8]))
        await transfer(session, ctx, caller)
        self.assertEqual(
            steps,
            [
                ("say", "Please h"),
                ("agent heard by all", False),
                ("agent heard by all", False),
                ("sip_1001 hears TR_desk", False),
                ("front-desk hears TR_caller", False),
                ("say", "Thank yo"),
                ("agent heard by all", True),
                ("sip_1001 hears TR_desk", True),
                ("front-desk hears TR_caller", True),
            ],
        )
    async def test_the_caller_gets_only_the_music_and_the_front_desk_only_the_voice(self):
        session, ctx, caller = setup()
        ctx.room.local_participant.track_publications = {"TR_voice": None}
        await transfer(session, ctx, caller)
        calls = ctx.room.local_participant.set_track_subscription_permissions.call_args_list
        allowed = {
            p.participant_identity: list(p.allowed_track_sids)
            for p in calls[1].kwargs["participant_permissions"]
        }
        self.assertEqual(allowed, {handoff.FRONT_DESK: ["TR_voice"], "sip_1001": ["TR_music"]})
        self.assertEqual(calls[-1].kwargs, {"allow_all_participants": True})

    async def test_a_refusal_removes_the_front_desk_before_the_caller_hears_again(self):
        session, ctx, caller = setup()
        self.ask.return_value = (False, "They will call you back.")
        steps = []
        ctx.api.room.remove_participant.side_effect = lambda r: steps.append(f"remove {r.identity}")
        ctx.room.local_participant.set_track_subscription_permissions.side_effect = (
            lambda **kw: steps.append(f"agent heard by all: {kw['allow_all_participants']}")
        )
        self.assertFalse(await transfer(session, ctx, caller))
        self.assertEqual(
            steps,
            ["agent heard by all: False"] * 2 + ["remove front-desk", "agent heard by all: True"],
        )
        line = session.say.call_args.args[0]
        remembered = session.current_agent.update_instructions.call_args.args[0]
        self.assertTrue(remembered.startswith("Be helpful."))
        self.assertIn('"They will call you back."', remembered)
        self.assertIn(handoff.DECLINED, line)
        self.assertIn("They will call you back.", line)
        self.assertTrue(session.input.audio_enabled)
        ctx.delete_room.assert_not_called()
        joins = [c.args[0].subscribe for c in ctx.api.room.update_subscriptions.call_args_list]
        self.assertNotIn(True, joins)

    async def test_a_broken_consultation_never_connects_the_two(self):
        session, ctx, caller = setup()
        self.ask.side_effect = RuntimeError("speech service down")
        self.assertFalse(await transfer(session, ctx, caller))
        ctx.api.room.remove_participant.assert_awaited_once()
        session.say.assert_called_with(handoff.FAILED)

    async def test_no_answer_apologises_and_listens_again(self):
        session, ctx, caller = setup()
        ctx.api.sip.create_sip_participant.side_effect = RuntimeError("no answer")
        self.assertFalse(await transfer(session, ctx, caller))
        self.assertTrue(session.input.audio_enabled)
        session.say.assert_called_with(handoff.FAILED)
        ctx.room.off.assert_called_once()

    async def test_failed_ringing_leg_does_not_end_the_callers_call(self):
        session, ctx, caller = setup()

        async def ring_then_fail(*args, **kwargs):
            hang_up(ctx, handoff.FRONT_DESK)
            raise RuntimeError("busy")

        ctx.api.sip.create_sip_participant.side_effect = ring_then_fail
        await transfer(session, ctx, caller)
        ctx.delete_room.assert_not_called()

    async def test_either_side_hanging_up_after_connecting_ends_the_call(self):
        for identity in ("sip_1001", handoff.FRONT_DESK):
            with self.subTest(identity):
                session, ctx, caller = setup()
                await transfer(session, ctx, caller)
                hang_up(ctx, identity)
                ctx.delete_room.assert_called_once()

    async def test_caller_hanging_up_while_ringing_ends_the_call_quietly(self):
        session, ctx, caller = setup()

        async def caller_leaves(*args, **kwargs):
            ctx.room.remote_participants.clear()
            hang_up(ctx, caller.identity)
            raise RuntimeError("room deleted")

        ctx.api.sip.create_sip_participant.side_effect = caller_leaves
        self.assertFalse(await transfer(session, ctx, caller))
        ctx.delete_room.assert_called_once()
        self.assertEqual(session.say.await_count, 1)  # only "please hold"

    async def test_a_second_request_while_ringing_is_ignored(self):
        session, ctx, caller = setup()
        session.input.audio_enabled = False
        self.assertFalse(await transfer(session, ctx, caller))
        ctx.api.sip.create_sip_participant.assert_not_called()


if __name__ == "__main__":
    unittest.main()
