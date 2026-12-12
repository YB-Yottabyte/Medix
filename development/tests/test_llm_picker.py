"""LLM picker: prompt has no labels, answers parse, the runner resumes, and scoring is paired.

Run: uv run --no-sync --with pytest python -m pytest development/tests/test_llm_picker.py -q
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import ClassVar

import pytest

from development.evaluation import llm_picker


def record(sample_id="7", gold="g"):
    return {
        "sample_id": sample_id,
        "question": "How to stretch the hip?",
        "gold_video_id": gold,
        "selector_pick": "k",
        "candidates": [
            {"video_id": "k", "title": "Knee stretch", "window_start": 0.0, "window_end": 60.0},
            {"video_id": "g", "title": "Hip stretch", "window_start": 30.0, "window_end": 90.0},
        ],
    }


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("B", "B"),
        (" b.", "B"),
        ("Clip A", "A"),
        ("NONE", "NONE"),
        ("none of them", "NONE"),
        ("<think>hmm A</think>B", "B"),
        ("E", None),
        ("I think", None),
        ("", None),
    ],
)
def test_parse_choice(text, expected):
    assert llm_picker.parse_choice(text, 2) == expected


def test_prompt_has_no_gold_and_maps_letters(tmp_path):
    (tmp_path / "g.json").write_text(
        json.dumps([{"start": 31, "duration": 2, "text": "lie on your back"}])
    )
    prompt, order = llm_picker.build_prompt(record(gold="SECRET"), tmp_path, seed=0)
    assert "SECRET" not in prompt and "gold" not in prompt.lower()
    assert sorted(order) == ["g", "k"]
    assert "lie on your back" in prompt and "(no transcript)" in prompt
    assert llm_picker.build_prompt(record(), tmp_path, seed=0)[1] == order  # reproducible shuffle


class FakeOllama(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        prompt = body["messages"][-1]["content"]
        letter = (
            "A" if "[A] Title: Hip" in prompt else "B"
        )  # always picks the hip clip, wherever it landed
        payload = json.dumps({"message": {"content": letter}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_):
        pass


def test_run_and_score_end_to_end(tmp_path, capsys):
    server = HTTPServer(("127.0.0.1", 0), FakeOllama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        inp = tmp_path / "val.top5.jsonl"
        inp.write_text("".join(json.dumps(record(str(i))) + "\n" for i in range(6)))
        out = tmp_path / "val.llm.jsonl"
        args = [
            "run",
            "--input",
            str(inp),
            "--transcripts",
            str(tmp_path),
            "--out",
            str(out),
            "--url",
            f"http://127.0.0.1:{server.server_port}",
            "--workers",
            "2",
            "--limit",
            "4",
        ]
        assert llm_picker.main(args) == 0
        assert llm_picker.main(args[:-2]) == 0  # resumes: only the remaining 2 are asked
        rows = [json.loads(line) for line in out.read_text().splitlines()]
        assert len(rows) == 6 and all(r["llm_pick"] == "g" for r in rows)
        assert llm_picker.main(["score", "--input", str(inp), "--results", str(out)]) == 0
        text = capsys.readouterr().out
        assert "learned selector alone:        0.0%" in text and "100.0%" in text
    finally:
        server.shutdown()


class RecordingOllama(BaseHTTPRequestHandler):
    bodies: ClassVar[list] = []

    def do_POST(self):  # noqa: N802
        RecordingOllama.bodies.append(
            json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        )
        payload = json.dumps(
            {"message": {"content": "B", "thinking": "the hip clip matches"}}
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_):
        pass


def test_reasoning_mode_is_sent_and_recorded(tmp_path):
    server = HTTPServer(("127.0.0.1", 0), RecordingOllama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        inp = tmp_path / "val.top5.jsonl"
        inp.write_text(json.dumps(record("1")) + "\n")
        out = tmp_path / "val.llm.think.jsonl"
        assert (
            llm_picker.main(
                [
                    "run",
                    "--input",
                    str(inp),
                    "--transcripts",
                    str(tmp_path),
                    "--out",
                    str(out),
                    "--url",
                    f"http://127.0.0.1:{server.server_port}",
                    "--think",
                ]
            )
            == 0
        )
        body = RecordingOllama.bodies[-1]
        assert body["think"] is True and body["options"]["num_predict"] > 8
        row = json.loads(out.read_text())
        assert row["think"] is True and row["choice"] == "B"
    finally:
        server.shutdown()
