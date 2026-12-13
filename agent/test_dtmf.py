"""Keypad menu tests.  Run:  python -m unittest -v"""

import unittest
from unittest.mock import MagicMock

from livekit import rtc

import agent


def keypress(digit: str, kind=rtc.ParticipantKind.PARTICIPANT_KIND_SIP):
    return MagicMock(digit=digit, participant=MagicMock(kind=kind))


class KeypadMenu(unittest.TestCase):
    def test_each_menu_key_has_its_own_reply(self):
        self.assertIn("sales", agent.dtmf_reply("1").lower())
        self.assertIn("support", agent.dtmf_reply("2").lower())
        self.assertIn("transfer", agent.dtmf_reply("0").lower())

    def test_unknown_key_reprompts_with_the_options(self):
        for digit in ("9", "#", "*"):
            reply = agent.dtmf_reply(digit)
            self.assertIn("1 for sales", reply)
            self.assertIn("2 for support", reply)

    def test_caller_keypress_interrupts_then_speaks(self):
        session = MagicMock()
        agent.handle_dtmf(session, keypress("1"))
        self.assertEqual(
            [c[0] for c in session.method_calls], ["interrupt", "say"]
        )
        session.say.assert_called_once_with(agent.dtmf_reply("1"))

    def test_keypress_not_from_the_phone_caller_is_ignored(self):
        session = MagicMock()
        agent.handle_dtmf(
            session, keypress("1", rtc.ParticipantKind.PARTICIPANT_KIND_STANDARD)
        )
        agent.handle_dtmf(session, MagicMock(digit="1", participant=None))
        self.assertEqual(session.method_calls, [])


if __name__ == "__main__":
    unittest.main()
