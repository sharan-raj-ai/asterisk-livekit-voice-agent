"""Response-time log tests.  Run:  python -m unittest -v"""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import latency


def message(role, **metrics):
    return SimpleNamespace(role=role, metrics=metrics)


class TurnLog(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "latency.jsonl"
        self.log = latency.TurnLog(self.path, call="call-1")

    def rows(self):
        return latency.load(self.path) if self.path.exists() else []

    def test_one_row_per_spoken_turn_with_every_stage(self):
        self.log.add(message("user", end_of_turn_delay=0.5, transcription_delay=0.1))
        self.log.add(message("assistant", e2e_latency=2.0, llm_node_ttft=0.9, tts_node_ttfb=0.4))
        self.assertEqual(
            self.rows(),
            [
                {
                    "call": "call-1",
                    "e2e_latency": 2.0,
                    "end_of_turn_delay": 0.5,
                    "transcription_delay": 0.1,
                    "llm_node_ttft": 0.9,
                    "tts_node_ttfb": 0.4,
                }
            ],
        )

    def test_scripted_lines_are_not_counted(self):
        # The greeting and keypad replies never touch the language model.
        self.log.add(message("assistant", tts_node_ttfb=0.4))
        self.log.add(message("user", end_of_turn_delay=0.5))
        self.log.add(message("assistant", e2e_latency=3.0, tts_node_ttfb=0.4))
        self.assertEqual(self.rows(), [])

    def test_items_that_are_not_messages_are_ignored(self):
        self.log.add(SimpleNamespace(type="agent_handoff"))
        self.assertEqual(self.rows(), [])


class Summary(unittest.TestCase):
    def test_reports_medians_and_counts(self):
        rows = [
            {"call": "a", "e2e_latency": 1.0, "llm_node_ttft": 0.2},
            {"call": "a", "e2e_latency": 2.0, "llm_node_ttft": 0.4},
            {"call": "b", "e2e_latency": 9.0},
        ]
        text = latency.summary(rows)
        self.assertIn("3 turns over 2 calls", text)
        self.assertIn("| Caller stops to agent audio starts | 2.00 | 3 |", text)
        self.assertIn("| LLM first token | 0.30 | 2 |", text)

    def test_load_reads_one_json_object_per_line(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x.jsonl"
            path.write_text(json.dumps({"call": "a"}) + "\n\n")
            self.assertEqual(latency.load(path), [{"call": "a"}])


if __name__ == "__main__":
    unittest.main()
