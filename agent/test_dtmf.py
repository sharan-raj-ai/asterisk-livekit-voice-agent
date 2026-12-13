"""Keypad menu and transfer tests.  Run:  python -m unittest -v"""

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from livekit import rtc

import agent


def keypress(digit: str, kind=rtc.ParticipantKind.PARTICIPANT_KIND_SIP):
    return MagicMock(digit=digit, participant=MagicMock(kind=kind))


class KeypadMenu(unittest.TestCase):
    def test_each_menu_key_has_its_own_reply(self):
        self.assertIn("book a table", agent.dtmf_reply("1"))
        self.assertIn("Lantern Street", agent.dtmf_reply("2"))

    def test_unknown_key_reprompts_with_the_options(self):
        for digit in ("9", "#", "*"):
            reply = agent.dtmf_reply(digit)
            self.assertIn("1 to book a table", reply)
            self.assertIn("2 for timings", reply)

    def test_caller_keypress_interrupts_then_speaks(self):
        session = MagicMock()
        agent.handle_dtmf(session, keypress("1"), MagicMock())
        self.assertEqual(
            [c[0] for c in session.method_calls], ["interrupt", "say"]
        )
        session.say.assert_called_once_with(agent.dtmf_reply("1"))

    def test_keypress_not_from_the_phone_caller_is_ignored(self):
        session = MagicMock()
        transfer = MagicMock()
        agent.handle_dtmf(
            session, keypress("0", rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD), transfer
        )
        agent.handle_dtmf(session, MagicMock(digit="0", participant=None), transfer)
        self.assertEqual(session.method_calls, [])
        transfer.assert_not_called()

    def test_zero_transfers_to_reception(self):
        session, transfer = MagicMock(), MagicMock()
        agent.handle_dtmf(session, keypress("0"), transfer)
        transfer.assert_called_once_with("1002")
        session.say.assert_not_called()


def call(caller_kind=rtc.ParticipantKind.PARTICIPANT_KIND_SIP):
    session = MagicMock()
    session.say = AsyncMock()
    ctx = MagicMock()
    ctx.room.name = "call-test"
    caller = MagicMock(kind=caller_kind, identity="sip_1001")
    ctx.room.remote_participants = {caller.identity: caller}
    ctx.api.sip.transfer_sip_participant = AsyncMock()
    return session, ctx


class Transfer(unittest.IsolatedAsyncioTestCase):
    """The cold (SIP REFER) path. The warm path is in test_handoff.py."""

    def setUp(self):
        patcher = patch.object(agent, "TRANSFER_MODE", "cold")
        patcher.start()
        self.addCleanup(patcher.stop)

    async def test_announces_then_refers_the_caller_to_asterisk(self):
        session, ctx = call()
        order = []
        session.say.side_effect = lambda text, **kw: order.append(text)
        ctx.api.sip.transfer_sip_participant.side_effect = lambda req: order.append("refer")

        self.assertTrue(await agent.transfer_caller(session, ctx, "1002"))

        self.assertEqual(order, ["Transferring you now.", "refer"])
        req = ctx.api.sip.transfer_sip_participant.call_args.args[0]
        self.assertEqual(req.participant_identity, "sip_1001")
        self.assertEqual(req.room_name, "call-test")
        self.assertEqual(req.transfer_to, "sip:1002@127.0.0.1:5070")

    async def test_extension_outside_the_allow_list_is_never_dialled(self):
        session, ctx = call()
        self.assertFalse(await agent.transfer_caller(session, ctx, "9999"))
        ctx.api.sip.transfer_sip_participant.assert_not_called()

    async def test_the_caller_is_never_transferred_to_the_calling_softphone(self):
        session, ctx = call()
        self.assertFalse(await agent.transfer_caller(session, ctx, "1001"))
        ctx.api.sip.transfer_sip_participant.assert_not_called()

    async def test_no_phone_caller_means_no_transfer(self):
        session, ctx = call(rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD)
        self.assertFalse(await agent.transfer_caller(session, ctx, "1002"))
        ctx.api.sip.transfer_sip_participant.assert_not_called()

    async def test_failure_apologises_and_stays_on_the_line(self):
        session, ctx = call()
        ctx.api.sip.transfer_sip_participant.side_effect = RuntimeError("busy")
        self.assertFalse(await agent.transfer_caller(session, ctx, "1002"))
        self.assertIn("sorry", session.say.call_args.args[0].lower())
        session.shutdown.assert_not_called()


if __name__ == "__main__":
    unittest.main()
