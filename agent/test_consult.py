"""Front desk consultation tests.  Run:  python -m unittest -v"""

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from livekit.agents import llm

import consult


def model(tool: str = "", arguments: str = "{}", text: str = ""):
    calls = [MagicMock(arguments=arguments)] if tool else []
    if tool:
        calls[0].name = tool
    stream = MagicMock()
    stream.collect = AsyncMock(return_value=MagicMock(tool_calls=calls, text=text))
    return MagicMock(chat=MagicMock(return_value=stream))


class Interpret(unittest.IsolatedAsyncioTestCase):
    async def test_the_tool_the_model_calls_is_the_verdict(self):
        history = llm.ChatContext.empty()
        history.add_message(role="user", content="Yes.")
        self.assertEqual(await consult.interpret(model("accept_call"), history), (True, ""))


    async def test_a_message_is_reworded_from_the_colleagues_words_alone(self):
        history = llm.ChatContext.empty()
        history.add_message(role="user", content="No. Call after six.")
        for found, message in (("true", "Please call after six."), ("false", "")):
            judge = model("decline_call", text="We will call you!")
            report = model("report_message", f'{{"has_message": {found}}}')
            reworded = model(text="Please call after six.")
            judge.chat.side_effect = [
                judge.chat.return_value,
                report.chat.return_value,
                reworded.chat.return_value,
            ]
            self.assertEqual(await consult.interpret(judge, history), (False, message))
            if message:
                sent = judge.chat.call_args.kwargs["chat_ctx"].items
                self.assertEqual([m.text_content for m in sent[1:]], ["No. Call after six."])

    async def test_the_caller_hears_a_quote_if_rewording_fails_or_adds_a_time(self):
        for broken in (
            model(text=""),
            model(text="We will call you on Monday at 3."),
            MagicMock(chat=MagicMock(side_effect=RuntimeError("down"))),
        ):
            self.assertEqual(
                await consult.rephrase(broken, "Call after six."),
                'They asked me to pass this on: "Call after six."',
            )
        digits = model(text="Please call after 6.")
        self.assertEqual(await consult.rephrase(digits, "Call after six."), "Please call after 6.")

    async def test_no_tool_call_means_unclear(self):
        history = llm.ChatContext.empty()
        history.add_message(role="user", content="Who is it?")
        answer = await consult.interpret(model(text="Sorry, can you take it?"), history)
        self.assertEqual(answer, (None, "Sorry, can you take it?"))


class DeskTrack(unittest.IsolatedAsyncioTestCase):
    async def test_waits_for_a_front_desk_that_is_not_visible_yet(self):
        ctx = MagicMock()
        ctx.room.remote_participants = {}
        publication = MagicMock()
        asyncio.get_running_loop().call_later(
            0.15,
            ctx.room.remote_participants.__setitem__,
            "front-desk",
            MagicMock(track_publications={"TR": publication}),
        )
        self.assertIs(await consult._desk_track(ctx, "front-desk"), publication.track)


class Memory(unittest.IsolatedAsyncioTestCase):
    async def test_a_message_given_before_the_no_is_not_lost(self):
        history = llm.ChatContext.empty()
        history.add_message(role="user", content="Tell them the food will be safe.")
        history.add_message(role="assistant", content="Can you take the call?")
        history.add_message(role="user", content="I can't.")
        with patch.object(consult, "read_message", AsyncMock(return_value="ok")) as read:
            await consult.interpret(model("decline_call"), history)
        self.assertEqual(read.call_args.args[1], "Tell them the food will be safe. I can't.")


class Ask(unittest.IsolatedAsyncioTestCase):
    async def run_ask(self, replies, verdicts=(), message=""):
        """Play `replies` as what the front desk does after each question; None is silence."""
        session = MagicMock()
        ctx = MagicMock()
        script = list(replies)
        real_next = consult._next_answer

        async def next_answer(heard):
            self.heard = heard
            ready.set()
            return await real_next(heard)

        ready = asyncio.Event()

        async def say(text, **kwargs):
            reply = script.pop(0) if script else None

            async def answer_once_listening():
                await ready.wait()
                ready.clear()
                self.deliver(ctx, reply)

            self.answers.append(asyncio.create_task(answer_once_listening()))

        session.say = AsyncMock(side_effect=say)
        self.answers = []
        with (
            patch.object(consult, "_next_answer", next_answer),
            patch.object(consult, "_desk_track", AsyncMock(return_value=None)),
            patch.object(consult, "interpret", AsyncMock(side_effect=list(verdicts))),
            patch.object(consult, "ANSWER_TIMEOUT", 0.05),
            patch.object(consult, "QUIET", 0.05),
            patch.object(consult, "read_message", AsyncMock(return_value=message)) as read,
        ):
            answer = await consult.ask(session, ctx, "front-desk", "sip_1001", "A party of 14.")
        self.read = read
        self.judged = session
        return answer, [c.args[0] for c in session.say.call_args_list]

    def deliver(self, ctx, reply):
        if reply is None:
            return
        kind, value = reply
        if kind == "speech":  # sentences with a pause between them
            queue = self.heard
            for index, sentence in enumerate(value):
                asyncio.get_running_loop().call_later(
                    index * 0.02, queue.put_nowait, ("speech", sentence)
                )
            return
        handlers = dict(c.args for c in ctx.room.on.call_args_list)
        if kind == "key":
            event = MagicMock(digit=value)
            event.participant.identity = "front-desk"
            handlers["sip_dtmf_received"](event)
        else:
            handlers["participant_disconnected"](MagicMock(identity=value))

    async def test_keys_one_and_two_answer_without_the_model(self):
        for digit, accepted in (("1", True), ("2", False)):
            answer, said = await self.run_ask([("key", digit)])
            self.assertEqual(answer, (accepted, ""))
            self.assertIn("A party of 14.", said[0])
            self.assertEqual(said[1:], [] if accepted else [consult.ASK_MESSAGE])

    async def test_a_pause_does_not_cut_the_answer_in_two(self):
        answer, said = await self.run_ask(
            [("speech", ["No.", "Tell them to call after six."])],
            verdicts=[(False, "They want you to call after six.")],
        )
        self.assertEqual(answer, (False, "They want you to call after six."))
        self.assertEqual(len(said), 1)

    async def test_no_first_then_the_message_when_asked(self):
        answer, said = await self.run_ask(
            [("speech", ["No."]), ("speech", ["Call after six."])],
            verdicts=[(False, "")],
            message="They want you to call after six.",
        )
        self.assertEqual(answer, (False, "They want you to call after six."))
        self.assertEqual(said[1], consult.ASK_MESSAGE)
        self.assertEqual(self.read.call_args.args[1], "Call after six.")

    async def test_what_is_said_to_the_front_desk_stays_out_of_the_callers_memory(self):
        await self.run_ask([("speech", ["No."]), None], verdicts=[(False, "")])
        kept = [c.kwargs["add_to_chat_ctx"] for c in self.judged.say.call_args_list]
        self.assertEqual(kept, [False, False])

    async def test_silence_is_asked_again_and_never_connects(self):
        answer, said = await self.run_ask([None, None, None])
        self.assertEqual(answer, (False, ""))
        self.assertEqual(said[1:], [consult.ASK_AGAIN] * 2)

    async def test_either_side_leaving_ends_the_question(self):
        for who in ("front-desk", "sip_1001"):
            answer, said = await self.run_ask([("left", who)])
            self.assertEqual((answer, len(said)), ((False, ""), 1))


if __name__ == "__main__":
    unittest.main()
