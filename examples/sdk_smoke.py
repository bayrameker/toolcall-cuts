# SPDX-License-Identifier: AGPL-3.0-only
"""Inspect outbound SDK bodies with a mock transport. No credentials or requests to providers."""

import json
from pathlib import Path

import httpx
import httpx2
from anthropic import Anthropic
from openai import OpenAI

from toolcall_cuts import plan

HERE = Path(__file__).parent


def fixture(name):
    return json.loads((HERE / f"{name}.json").read_text())


def capture(request):
    body = json.loads(request.content)
    style, key, expected = {
        "/chat/completions": ("chat", "messages", [0, 1, 4, 5]),
        "/responses": ("responses", "input", [0, 4]),
        "/v1/messages": ("messages", "messages", [0, 1]),
    }[request.url.path]
    result = plan(body[key], style)
    if result["safe_cuts"] != expected:
        raise AssertionError(style)
    print(style, result["status"], result["safe_cuts"])
    transport = httpx2 if isinstance(request, httpx2.Request) else httpx
    return transport.Response(200, json={})


def main():
    with httpx.Client(transport=httpx.MockTransport(capture)) as client:
        opts = dict(
            api_key="local-example",
            base_url="https://example.invalid/",
            http_client=client,
        )
        ai = OpenAI(**opts)
        ai.chat.completions.create(
            model="local", messages=fixture("parallel"), stream=False
        )
        ai.responses.create(model="local", input=fixture("interleaved"), stream=False)
    with httpx2.Client(transport=httpx2.MockTransport(capture)) as client:
        Anthropic(
            api_key="local-example",
            base_url="https://example.invalid/",
            http_client=client,
        ).messages.create(
            model="local", max_tokens=8, messages=fixture("running"), stream=False
        )


if __name__ == "__main__":
    main()
