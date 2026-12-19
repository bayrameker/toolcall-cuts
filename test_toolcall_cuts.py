# SPDX-License-Identifier: AGPL-3.0-only
import io
import itertools
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from toolcall_cuts import main, plan


def sample(name):
    return json.loads(
        (Path(__file__).parent / "examples" / (name + ".json")).read_text()
    )


class Cuts(unittest.TestCase):
    def test_gateway_policy_is_separate_from_pairing(self):
        path = str(Path(__file__).parent / "examples/strict-gateway.json")
        for flags, code in [([], 0), (["--require-contiguous"], 1)]:
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(main(["responses", path, *flags]), code)
            report = json.loads(out.getvalue())
            self.assertEqual(report["status"], "closed")
            self.assertEqual(report["first_interruption"], 3)
            self.assertEqual(report["safe_cuts"], [0, 5])

    def test_non_tool_rows_outside_a_batch_are_fine(self):
        message = {"role": "assistant", "content": "text"}
        history = [message, *sample("interleaved"), message]
        self.assertNotIn("first_interruption", plan(history, "responses"))

    def test_batch_is_indivisible(self):
        rows = sample("parallel")
        before = json.dumps(rows)
        report = plan(rows, "chat", 3)
        self.assertEqual(report["safe_cuts"], [0, 1, 4, 5])
        self.assertFalse(report["allowed"])
        self.assertEqual((report["keep_more"], report["keep_less"]), (1, 4))
        self.assertEqual(json.dumps(rows), before)

    def test_all_orders_and_boundaries(self):
        # Independent oracle: a boundary is safe iff no pair straddles it.
        for n in range(1, 5):
            events = [
                (i, k)
                for i in range(n)
                for k in ("function_call", "function_call_output")
            ]
            for order in itertools.permutations(events):
                ends = [
                    (order.index(pair), order.index((pair[0], "function_call_output")))
                    for pair in events[::2]
                ]
                if any(a > b for a, b in ends):
                    continue
                rows = [{"type": k, "call_id": str(i)} for i, k in order]
                expected = [
                    cut
                    for cut in range(2 * n + 1)
                    if not any(a < cut <= b for a, b in ends)
                ]
                self.assertEqual(plan(rows, "responses")["safe_cuts"], expected)

    def test_running_result_needs_a_late_result(self):
        rows = sample("running")
        self.assertEqual(plan(rows, "messages", 2)["keep_less"], None)
        rows.extend(
            [
                {"role": "assistant", "content": "Waiting"},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "a",
                            "status": "failed",
                            "content": "Error",
                        }
                    ],
                },
            ]
        )
        self.assertEqual(plan(rows, "messages")["safe_cuts"], [0, 1, 5])

    def test_pending_call_protects_the_entire_tail(self):
        report = plan(sample("parallel")[:3], "chat", 3)
        self.assertEqual(
            (report["status"], report["open_calls"], report["first_open_row"]),
            ("pending", 1, 1),
        )
        self.assertFalse(report["allowed"])
        self.assertIsNone(report["keep_less"])

    def test_compaction_failure_shapes(self):
        rows = sample("parallel")
        for history, issue in [
            (rows[2:], "orphan_result"),
            (rows[:2] + [rows[-1]] + rows[2:], "interrupted_batch"),
            (rows[:3] + [rows[2]], "duplicate_result"),
            (rows + [rows[1]], "reused_id"),
        ]:
            result = plan(history, "chat")
            self.assertEqual(result["error"], issue)
            self.assertNotIn("safe_cuts", result)

    def test_misplaced_result(self):
        rows = sample("running")
        rows[-1]["content"].insert(0, {"type": "text", "text": "summary"})
        self.assertEqual(plan(rows, "messages")["error"], "result_after_content")

    def test_incomplete_batch(self):
        rows = sample("running")
        rows[-1]["content"].pop()
        self.assertEqual(plan(rows, "messages")["error"], "incomplete_batch")

    def test_mixed_formats_and_invalid_cuts(self):
        for style, name in [
            ("responses", "parallel"),
            ("chat", "running"),
            ("responses", "running"),
            ("messages", "parallel"),
        ]:
            with self.assertRaises(ValueError):
                plan(sample(name), style)
        for k in [-1, 6, False, 1.5]:
            with self.assertRaises(ValueError):
                plan(sample("parallel"), "chat", k)

    def test_responses_call_id_and_kind(self):
        rows = sample("interleaved")
        self.assertEqual(plan(rows, "responses")["safe_cuts"], [0, 4])
        rows[-1]["type"] = "custom_tool_call_output"
        self.assertEqual(plan(rows, "responses")["error"], "orphan_result")

    def test_cli_no_identifiers(self):
        for data, flags, expected in [
            (sample("parallel"), ["--cut", "2"], 1),
            (sample("parallel"), ["--cut", "1"], 0),
            (sample("parallel")[:2], ["--require-closed"], 1),
            ([{"role": "tool", "tool_call_id": "SENSITIVE"}], [], 1),
            ([], [], 2),
        ]:
            out = io.StringIO()
            with (
                patch(
                    "sys.stdin",
                    io.TextIOWrapper(
                        io.BytesIO(json.dumps({"messages": data}).encode())
                    ),
                ),
                redirect_stdout(out),
                redirect_stderr(out),
            ):
                self.assertEqual(main(["chat", "-", *flags]), expected)
            self.assertNotIn("SENSITIVE", out.getvalue())
            self.assertIsInstance(json.loads(out.getvalue()), dict)

    def test_whole_exchange_missing(self):
        rows = [sample("parallel")[0], sample("parallel")[-1]]
        with (
            patch("sys.stdin", io.TextIOWrapper(io.BytesIO(json.dumps(rows).encode()))),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(main(["chat", "-", "--expect-calls", "2"]), 1)
            self.assertFalse(json.loads(out.getvalue())["count_matches"])

    def test_ambiguous_json(self):
        raw = b'[{"role":"tool","role":"user","tool_call_id":"hidden"}]'
        with (
            patch("sys.stdin", io.TextIOWrapper(io.BytesIO(raw))),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(main(["chat", "-"]), 2)

    def test_no_external_state(self):
        text = json.dumps(
            {"previous_response_id": "prev", "input": sample("interleaved")}
        )
        with (
            patch("sys.stdin", io.TextIOWrapper(io.BytesIO(text.encode()))),
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(main(["responses", "-"]), 2)

    def test_repeated_progress(self):
        rows = sample("running")
        rows.extend(
            [
                {"role": "assistant", "content": "Waiting"},
                {"role": "user", "content": [rows[2]["content"][0]]},
            ]
        )
        self.assertEqual(plan(rows, "messages")["open_calls"], 1)
