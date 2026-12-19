# toolcall-cuts

**Where can I trim this conversation without leaving a tool result behind?**

Run this small, read-only check before replacing a prefix of an agent history with a summary. It works on saved JSON, uses the Python standard library and prints only counts, positions and fixed diagnostic codes. No model or credentials are needed.

## A five-message example

Two calls run in parallel. The second finishes first. The compactor wants to remove three messages.

| Row | Message                    | Cut after this row |
| --: | -------------------------- | ------------------ |
|   0 | User asks for a comparison | Allowed            |
|   1 | Assistant requests A and B | A and B are open   |
|   2 | B returns                  | A is open          |
|   3 | A returns                  | Allowed            |
|   4 | Assistant answers          | End of history     |

Run from a checkout with Python 3.10 or later.

```sh
python3 toolcall_cuts.py chat examples/parallel.json --cut 3
```

```json
{
  "status": "closed",
  "calls": 2,
  "open_calls": 0,
  "safe_cuts": [0, 1, 4, 5],
  "requested": 3,
  "allowed": false,
  "keep_more": 1,
  "keep_less": 4
}
```

The check exits **1**. Removing three rows would leave A's result without its call. Remove one row to preserve both calls, or four to remove the entire exchange. The tool never rewrites the history, drops a result or fabricates a response.

## Integrate with a compactor

For a standalone command, run `python3 -m pip install .` in a virtual environment. The installed command is `toolcall-cuts`. Each command accepts a file or `-` for standard input. Supply a JSON array or a request object containing the array.

```sh
toolcall-cuts chat examples/parallel.json --cut 1 --require-closed --expect-calls 2
toolcall-cuts messages examples/running.json
toolcall-cuts responses examples/interleaved.json --cut 0
```

A history can lose a whole exchange and remain perfectly paired. Use `--expect-calls N` on a known fixture to catch a changed call count. A count cannot detect a one-for-one replacement.

For direct Python use, pass a list of message or input objects to `plan`.

```python
import json
from pathlib import Path
from toolcall_cuts import plan

rows = json.loads(Path("examples/parallel.json").read_text())
report = plan(rows, "chat", cut=3)
if report["status"] == "invalid":
    raise ValueError(report["error"])
retained = rows[report["keep_more"]:]
assert len(retained) == 4
```

A cut of **k** removes the first **k** rows. Zero preserves everything. The last boundary of a closed conversation leaves an empty suffix and is never suggested as `keep_less`. If no later nonempty boundary exists, `keep_less` is null. A pending call protects the suffix back to the last closed boundary. Always recheck the final request after inserting a summary.

| Exit | Meaning                                                                                                                                                 |
| ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 0    | The requested boundary preserves the tracked exchanges, or a report was requested without a cut                                                         |
| 1    | An interrupted group under the optional policy, invalid pairing, a count mismatch, a cut across an exchange, or unfinished work with `--require-closed` |
| 2    | Unreadable input, out-of-range cut or unsupported format                                                                                                |

## When the output exists but a gateway still rejects it

[OpenCode #54698](https://github.com/anomalyco/opencode/issues/54698) reports a gateway that rejects a non-tool item between two outputs. A simple check for missing IDs would pass. The [example](examples/strict-gateway.json) keeps both outputs and inserts an assistant message at row 3.

```sh
toolcall-cuts responses examples/strict-gateway.json
toolcall-cuts responses examples/strict-gateway.json --require-contiguous
```

Both reports say `"status":"closed"` and `"first_interruption":3`. Only the second command exits 1. This optional policy flags any message or reasoning item inside an open batch. Use it when targeting a gateway that requires uninterrupted groups. It does not inspect message text or try to mimic a particular gateway's exceptions.

## Supported history shapes

- **chat** reads `messages`. An assistant's `tool_calls` must be answered by a contiguous batch of `tool` messages using `tool_call_id`. Results can arrive out of order.
- **messages** reads Anthropic client [tool blocks](https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls). The next user message must begin with the results for the batch. An [async result](https://platform.claude.com/docs/en/agents-and-tools/tool-use/make-tool-calls-async) marked `running` keeps the original call open through subsequent turns until a final result arrives. See [the fixture](examples/running.json).
- **responses** reads an inline OpenAI Responses `input` list. It pairs [function calls](https://developers.openai.com/api/docs/guides/function-calling) and custom tool calls with the corresponding output kind and `call_id`. Include the earlier calls. References to provider-managed conversation state cannot establish a local boundary.

Use one ordered history with unique call identifiers per tool kind. A malformed exchange returns its first diagnostic and no suggested cuts. The check covers pairing only. It cannot certify token budgets, reasoning item dependencies, server tools, provider-specific turn rules or summary fidelity. Use completed message objects, not streaming deltas. A safe cut can still lose information your application needs.

## Why this exists

[Goose #13934](https://github.com/aaif-goose/goose/issues/13934) describes an in-flight call separated from its result by a summary. [OpenCode #68981](https://github.com/anomalyco/opencode/issues/68981) describes a reported missing output during provider switching even though the result was present. These are motivating reports. The fixtures are synthetic and the check runs alongside your existing compactor.

## Verification

`python3 -m unittest -v` includes all 2,617 valid interleavings of one to four distinct call/output pairs. The independent check compares each proposed cut with every original pair's positions. To check the three outbound request shapes in an isolated environment, the optional [SDK example](examples/sdk_smoke.py) uses mock transports.

```sh
python3 -m pip install openai==3.74.1 anthropic==2.23.0 httpx==0.29.0 httpx2==2.18.1
python3 -m examples.sdk_smoke
```

This tests serialization only. No live API is called.

[Contributing](CONTRIBUTING.md) · [AGPL-3.0-only](LICENSE) · Bayram Eker
