"""Response-time log: one row per spoken turn that the language model answered.

The agent appends to latency.jsonl during calls. Print the summary with:
    python latency.py
"""

import json
import statistics
import sys
from pathlib import Path

LOG_PATH = Path(__file__).with_name("latency.jsonl")

USER_STAGES = ("end_of_turn_delay", "transcription_delay")
AGENT_STAGES = ("llm_node_ttft", "tts_node_ttfb")
LABELS = {
    "e2e_latency": "Caller stops to agent audio starts",
    "end_of_turn_delay": "End of caller's turn detected",
    "transcription_delay": "Final transcript",
    "llm_node_ttft": "LLM first token",
    "tts_node_ttfb": "TTS first audio",
}


class TurnLog:
    """Pairs the caller's timings with the reply's timings and writes one row."""

    def __init__(self, path: Path, call: str) -> None:
        self.path = path
        self.call = call
        self._user: dict = {}

    def add(self, item: object) -> None:
        role = getattr(item, "role", None)
        metrics = getattr(item, "metrics", None) or {}
        if role == "user":
            self._user = {k: metrics[k] for k in USER_STAGES if k in metrics}
        elif role == "assistant":
            # Scripted lines (greeting, keypad replies) have no LLM timing: skip them.
            if "e2e_latency" in metrics and "llm_node_ttft" in metrics:
                row = {"call": self.call, "e2e_latency": metrics["e2e_latency"], **self._user}
                row.update({k: metrics[k] for k in AGENT_STAGES if k in metrics})
                with self.path.open("a") as f:
                    f.write(json.dumps(row) + "\n")
            self._user = {}


def load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def summary(rows: list[dict]) -> str:
    calls = len({r["call"] for r in rows})
    lines = [
        f"{len(rows)} turns over {calls} calls",
        "",
        "| Stage | Median (s) | Turns |",
        "|---|---|---|",
    ]
    for key, label in LABELS.items():
        values = [r[key] for r in rows if key in r]
        if values:
            lines.append(f"| {label} | {statistics.median(values):.2f} | {len(values)} |")
    return "\n".join(lines)


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else LOG_PATH
    if not path.exists():
        sys.exit(f"No timings yet: {path} does not exist.")
    print(summary(load(path)))
