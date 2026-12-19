# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Bayram Eker
"""Find prefix cuts that preserve tool exchanges in a single conversation."""

import argparse
import json
import sys
from pathlib import Path

FORMATS = ("chat", "messages", "responses")


def _id(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("expected a non-empty call identifier")
    return value


def _object(value):
    if not isinstance(value, dict):
        raise ValueError("expected an object")
    return value


def _events(row, style):
    """Yield (operation, call key) without reading arguments or results."""
    _object(row)
    if style != "messages" and isinstance(row.get("content"), list):
        if any(
            _object(b).get("type") in ("tool_use", "tool_result", "server_tool_use")
            for b in row["content"]
        ):
            raise ValueError("unexpected Messages block")
    if style == "responses":
        if "tool_calls" in row or row.get("role") in ("tool", "function"):
            raise ValueError("unexpected Chat Completions row")
        kind = row.get("type", "message" if "role" in row else None)
        if kind == "message" and row.get("role") not in (
            "assistant",
            "developer",
            "system",
            "user",
        ):
            raise ValueError("unsupported Responses message")
        if kind in ("message", "reasoning"):
            return
        if kind not in (
            "function_call",
            "function_call_output",
            "custom_tool_call",
            "custom_tool_call_output",
        ):
            raise ValueError("unsupported Responses item")
        base = kind.removesuffix("_output")
        yield ("end" if kind != base else "call", (base, _id(row.get("call_id"))))
        return

    role = row.get("role")
    if style == "chat":
        if (
            role not in ("system", "developer", "user", "assistant", "tool")
            or row.get("function_call") is not None
        ):
            raise ValueError("unsupported Chat Completions message")
        if "tool_calls" in row and role != "assistant":
            raise ValueError("unexpected tool_calls")
        if role == "tool":
            yield "end", _id(row.get("tool_call_id"))
        calls = row.get("tool_calls")
        if calls is not None:
            if not isinstance(calls, list):
                raise ValueError("expected a tool_calls list")
            for call in calls:
                yield "call", _id(_object(call).get("id"))
        return

    if role not in ("assistant", "user") or "tool_calls" in row:
        raise ValueError("unsupported Messages role")
    content = row.get("content")
    if isinstance(content, str):
        return
    if not isinstance(content, list):
        raise ValueError("expected content blocks")
    other_content = False
    for block in content:
        kind = _object(block).get("type")
        if kind == "tool_use" and role == "assistant":
            yield "call", _id(block.get("id"))
        elif kind == "tool_result" and role == "user":
            if other_content:
                yield "misplaced", None
                return
            status = block.get("status", "completed")
            if status not in ("running", "completed", "failed"):
                raise ValueError("unsupported result status")
            yield (
                "running" if status == "running" else "end",
                _id(block.get("tool_use_id")),
            )
        elif kind in ("text", "image", "document", "thinking", "redacted_thinking"):
            other_content = True
        else:
            raise ValueError("unsupported content block")


def plan(rows, style, cut=None):
    """Cut k removes rows[:k]. Only the call/result boundary is checked."""
    if style not in FORMATS or not isinstance(rows, list) or not rows:
        raise ValueError("supply a non-empty conversation and a supported format")
    if cut is not None and (type(cut) is not int or not 0 <= cut <= len(rows)):
        raise ValueError("cut outside conversation")

    active = {}  # key -> original call row, including acknowledged async calls
    waiting = set()  # calls needing a first response
    seen = set()
    first_interruption = None
    safe = [0]
    count = 0

    def error(code, index):
        # A broken history has no recommended cuts. Do not echo provider IDs.
        return {"status": "invalid", "error": code, "row": index}

    for index, row in enumerate(rows):
        events = list(_events(row, style))
        # Some gateways end a batch at the first non-tool item. Keep pairing
        # through it so the caller can distinguish ordering from data loss.
        if (
            style == "responses"
            and active
            and not events
            and first_interruption is None
        ):
            first_interruption = index
        if waiting and style != "responses" and (not events or events[0][0] == "call"):
            return error("interrupted_batch", index)
        replied = set()
        for op, key in events:
            if op == "misplaced":
                return error("result_after_content", index)
            if op == "call":
                if key in seen:
                    return error("reused_id", index)
                count += 1
                seen.add(key)
                active[key] = index
                waiting.add(key)
                continue
            if key in replied or (key in seen and key not in active):
                return error("duplicate_result", index)
            if key not in active:
                return error("orphan_result", index)
            replied.add(key)
            waiting.discard(key)
            if op == "end":
                del active[key]
        if style == "messages" and waiting and row["role"] == "user":
            return error("incomplete_batch", index)
        if not active:
            safe.append(index + 1)

    report = {
        "status": "pending" if active else "closed",
        "calls": count,
        "open_calls": len(active),
        "safe_cuts": safe,
    }
    if first_interruption is not None:
        report["first_interruption"] = first_interruption
    if active:
        report["first_open_row"] = min(active.values())
    if cut is not None:
        report["requested"] = cut
        report["allowed"] = cut in safe
        report["keep_more"] = max(k for k in safe if k <= cut)
        # Never suggest dropping the entire retained tail to satisfy the check.
        report["keep_less"] = next((k for k in safe if cut <= k < len(rows)), None)
    return report


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("ambiguous JSON member")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("style", choices=FORMATS)
    parser.add_argument("file", help="JSON array or request object, or - for stdin")
    parser.add_argument("--cut", type=int, help="number of leading rows to remove")
    parser.add_argument(
        "--require-closed", action="store_true", help="fail if any call remains open"
    )
    parser.add_argument(
        "--expect-calls",
        type=int,
        help="fail if the detected count differs from a known fixture",
    )
    parser.add_argument(
        "--require-contiguous",
        action="store_true",
        help="fail if a non-tool item interrupts an open Responses batch",
    )
    args = parser.parse_args(argv)
    if args.require_contiguous and args.style != "responses":
        parser.error("--require-contiguous applies to responses only")
    if args.expect_calls is not None and args.expect_calls < 0:
        parser.error("--expect-calls cannot be negative")
    try:
        data = json.loads(
            sys.stdin.buffer.read()
            if args.file == "-"
            else Path(args.file).read_bytes(),
            object_pairs_hook=_unique,
        )
        if isinstance(data, dict):
            if args.style == "responses" and (
                data.get("previous_response_id") or data.get("conversation")
            ):
                raise ValueError("external state")
            data = data["input" if args.style == "responses" else "messages"]
        result = plan(data, args.style, args.cut)
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        print(
            '{"status":"error","error":"invalid_input_or_unsupported_format"}',
            file=sys.stderr,
        )
        return 2
    if args.expect_calls is not None and "calls" in result:
        result["count_matches"] = result["calls"] == args.expect_calls
    print(json.dumps(result, separators=(",", ":")))
    return int(
        result["status"] == "invalid"
        or (args.require_contiguous and "first_interruption" in result)
        or result.get("allowed") is False
        or result.get("count_matches") is False
        or (args.require_closed and result["status"] == "pending")
    )


if __name__ == "__main__":
    sys.exit(main())
