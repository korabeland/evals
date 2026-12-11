"""Settings are tested at the receiving HTTP endpoint, including tool replay."""

import json
import pytest
from proxy import LoggingProxy
from request_settings import native_request
from test_proxy import stub_upstream, call, free_port


def test_native_request_only_caps_output_token_fields():
    request = {
        "model": "m",
        "messages": [],
        "max_completion_tokens": 80,
        "top_p": 0.9,
        "top_k": 40,
        "stop": ["new"],
        "seed": 2,
        "options": {
            "num_predict": 100,
            "top_p": 0.3,
            "top_k": 10,
            "stop": ["old"],
            "seed": 1,
        },
    }

    result = native_request(request, {"max_tokens": 64})

    assert result["options"] == {
        "num_predict": 64,
        "top_p": 0.9,
        "top_k": 40,
        "stop": ["new"],
        "seed": 2,
    }


@pytest.mark.parametrize(
    "path", ["/v1/messages?beta=true", "/v1/chat/completions?trace=1"]
)
def test_query_parameters_do_not_bypass_native_settings(path):
    from test_proxy import content_length_responder

    answer = {
        "message": {"content": "done"},
        "done": True,
        "prompt_eval_count": 3,
        "eval_count": 2,
    }
    with stub_upstream(content_length_responder(json.dumps(answer).encode())) as (
        port,
        received,
    ):
        proxy = LoggingProxy(f"http://127.0.0.1:{port}", free_port())
        proxy.request_settings = {
            "context_length": 4096,
            "temperature": 0.2,
            "thinking": False,
        }
        proxy.start()
        try:
            request = {
                "model": "m",
                "max_tokens": 100,
                "stream": False,
                "messages": [{"role": "user", "content": "work"}],
            }
            status, body = call(proxy, path=path, body=json.dumps(request).encode())
            assert status == 200
            assert received[0]["path"] == "/api/chat"
            native = json.loads(received[0]["body"])
            assert native["think"] is False
            assert native["options"] == {
                "num_ctx": 4096,
                "temperature": 0.2,
                "num_predict": 100,
            }
            assert proxy.applied_settings == {
                "context_length",
                "temperature",
                "thinking",
            }
        finally:
            proxy.stop()


@pytest.mark.parametrize(
    "provider, path, field, value",
    [
        ("ollama-cloud", "/v1/messages?beta=true", "thinking", {"type": "disabled"}),
        (
            "ollama-cloud",
            "/v1/chat/completions?trace=1",
            "reasoning",
            {"effort": "none"},
        ),
        ("ollama-cloud", "/api/chat?trace=1", "think", False),
        ("openrouter", "/v1/chat/completions?trace=1", "reasoning", {"enabled": False}),
    ],
)
def test_query_parameters_preserve_cloud_settings(provider, path, field, value):
    from test_proxy import content_length_responder

    with stub_upstream(
        content_length_responder(b'{"usage":{"input_tokens":3,"output_tokens":2}}')
    ) as (port, received):
        proxy = LoggingProxy(f"http://127.0.0.1:{port}", free_port())
        proxy.native_settings = False
        proxy.reasoning_provider = provider
        proxy.request_settings = {"temperature": 0.2, "thinking": False}
        proxy.start()
        try:
            request = {
                "model": "m",
                "stream": False,
                "messages": [{"role": "user", "content": "work"}],
            }
            status, body = call(proxy, path=path, body=json.dumps(request).encode())
            assert status == 200
            assert received[0]["path"] == path
            forwarded = json.loads(received[0]["body"])
            assert forwarded[field] == value
            assert proxy.applied_settings == {"temperature", "thinking"}
        finally:
            proxy.stop()


def test_native_bridge_applies_settings_and_translates_tools():
    def responder(handler):
        body = (
            json.dumps(
                {
                    "message": {
                        "content": "",
                        "thinking": "check",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "write",
                                    "arguments": {"path": "out", "content": "ok"},
                                }
                            }
                        ],
                    },
                    "done": False,
                }
            )
            + "\n"
            + json.dumps(
                {
                    "message": {"content": ""},
                    "done": True,
                    "prompt_eval_count": 12,
                    "eval_count": 7,
                }
            )
            + "\n"
        ).encode()
        handler.send_response(200)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)

    with stub_upstream(responder) as (port, received):
        proxy = LoggingProxy(f"http://127.0.0.1:{port}", free_port())
        proxy.request_settings = {
            "context_length": 4096,
            "temperature": 0.2,
            "thinking": False,
        }
        proxy.start()
        try:
            status, body = call(
                proxy,
                path="/v1/chat/completions",
                body=json.dumps(
                    {
                        "model": "m",
                        "messages": [
                            {
                                "role": "user",
                                "content": [{"type": "text", "text": "hello"}],
                            }
                        ],
                        "tools": [],
                        "stream": True,
                    }
                ).encode(),
            )
            assert status == 200
            sent = json.loads(received[0]["body"])
            assert received[0]["path"] == "/api/chat"
            assert (
                sent["options"] == {"num_ctx": 4096, "temperature": 0.2}
                and sent["think"] is False
            )
            assert sent["messages"][0]["content"] == "hello"
            text = body.decode()
            assert "reasoning_content" in text and "call_0" in text and "[DONE]" in text
            snap = proxy.metrics.snapshot()
            assert (snap["prompt_tokens"], snap["completion_tokens"]) == (12, 7)
            assert proxy.applied_settings == {
                "context_length",
                "temperature",
                "thinking",
            }
        finally:
            proxy.stop()


def test_tool_arguments_are_objects_on_native_replay():
    obj = {
        "model": "m",
        "messages": [
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_0",
                        "function": {"name": "bash", "arguments": '{"command":"ls"}'},
                    }
                ],
            },
            {"role": "tool", "content": "out", "tool_call_id": "call_0"},
        ],
    }
    translated = native_request(obj, {"context_length": 1234})
    assert translated["messages"][0]["tool_calls"][0]["function"]["arguments"] == {
        "command": "ls"
    }
    assert translated["messages"][0]["content"] == ""
    assert translated["messages"][1]["tool_call_id"] == "call_0"
    assert translated["messages"][1]["tool_name"] == "bash"


@pytest.mark.parametrize(
    "name_fields", [{}, {"name": "explicit"}, {"tool_name": "native"}]
)
def test_tool_replay_names_follow_preceding_invocations(name_fields):
    messages = [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "call_0", "function": {"name": "bash", "arguments": "{}"}},
                {"id": "call_1", "function": {"name": "read", "arguments": "{}"}},
            ],
        },
        {
            "role": "tool",
            "tool_call_id": "call_1",
            "content": [{"type": "text", "text": "file contents"}],
        },
        {"role": "tool", "tool_call_id": "call_0", "content": ""},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "call_0", "function": {"name": "write", "arguments": "{}"}}
            ],
        },
        {"role": "tool", "tool_call_id": "call_0", "content": "written", **name_fields},
    ]
    obj = {"model": "m", "messages": messages}
    before = json.loads(json.dumps(obj))
    translated = native_request(obj, {})["messages"]
    assert [
        message["tool_name"] for message in translated if message["role"] == "tool"
    ] == [
        "read",
        "bash",
        name_fields.get("tool_name") or name_fields.get("name") or "write",
    ]
    assert translated[1]["content"] == "file contents"
    assert all(
        "name" not in message for message in translated if message["role"] == "tool"
    )
    assert obj == before


@pytest.mark.parametrize(
    "name_fields",
    [
        {"name": "bash"},
        {"tool_name": "bash"},
        {"tool_name": "bash", "name": "other"},
    ],
)
def test_tool_replay_accepts_explicit_names_without_invocations(name_fields):
    translated = native_request(
        {"model": "m", "messages": [{"role": "tool", "content": "out", **name_fields}]},
        {},
    )
    assert translated["messages"] == [
        {"role": "tool", "tool_name": "bash", "content": "out"}
    ]


@pytest.mark.parametrize(
    "history",
    [
        [],
        [
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "other", "function": {"name": "bash", "arguments": "{}"}}
                ],
            }
        ],
    ],
)
def test_tool_replay_rejects_missing_or_future_invocations(history):
    obj = {
        "model": "m",
        "messages": [
            *history,
            {"role": "tool", "tool_call_id": "call_0", "content": "out"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": "call_0", "function": {"name": "bash", "arguments": "{}"}}
                ],
            },
        ],
    }
    with pytest.raises(
        ValueError, match="tool result has no name or preceding tool call"
    ):
        native_request(obj, {})


def test_tool_replay_rejects_unresolved_names_before_upstream():
    from test_proxy import content_length_responder

    with stub_upstream(content_length_responder(b"{}")) as (port, received):
        proxy = LoggingProxy(f"http://127.0.0.1:{port}", free_port())
        proxy.request_settings = {"temperature": 0.2}
        proxy.start()
        try:
            obj = {
                "model": "m",
                "messages": [
                    {"role": "tool", "tool_call_id": "unknown", "content": "out"}
                ],
            }
            status, body = call(
                proxy, path="/v1/chat/completions", body=json.dumps(obj).encode()
            )
            assert status == 400
            assert (
                json.loads(body)["error"]["message"]
                == "tool result has no name or preceding tool call"
            )
            assert received == [] and proxy.applied_settings == set()
        finally:
            proxy.stop()


@pytest.mark.parametrize("stream", [False, True])
def test_openai_thinking_survives_tool_response_replay(stream):
    from test_proxy import chunked_responder, content_length_responder

    answer = {
        "message": {
            "thinking": "plan",
            "content": "",
            "tool_calls": [
                {"function": {"name": "bash", "arguments": {"command": "pwd"}}}
            ],
        },
        "done": True,
        "prompt_eval_count": 3,
        "eval_count": 2,
    }
    pieces = [
        {"message": {"thinking": "pl"}, "done": False},
        {
            "message": {
                "thinking": "an",
                "tool_calls": answer["message"]["tool_calls"],
            },
            "done": False,
        },
        dict(answer, message={}),
    ]
    responder = (
        chunked_responder([(json.dumps(item) + "\n").encode() for item in pieces])
        if stream
        else content_length_responder(json.dumps(answer).encode())
    )
    with stub_upstream(responder) as (port, received):
        proxy = LoggingProxy(f"http://127.0.0.1:{port}", free_port())
        proxy.request_settings = {"temperature": 0.2, "thinking": True}
        proxy.start()
        try:
            request = {
                "model": "m",
                "stream": stream,
                "messages": [{"role": "user", "content": "work"}],
            }
            status, body = call(
                proxy, path="/v1/chat/completions", body=json.dumps(request).encode()
            )
            assert status == 200
            if stream:
                deltas = [
                    json.loads(line[6:])["choices"][0]["delta"]
                    for line in body.decode().splitlines()
                    if line.startswith("data: {")
                ]
                message = {
                    "role": "assistant",
                    "content": "",
                    "reasoning_content": "".join(
                        delta.get("reasoning_content", "") for delta in deltas
                    ),
                    "tool_calls": [
                        call for delta in deltas for call in delta.get("tool_calls", [])
                    ],
                }
            else:
                message = json.loads(body)["choices"][0]["message"]
            assert message["reasoning_content"] == "plan"
            tool_id = message["tool_calls"][0]["id"]
            request["messages"] += [
                message,
                {"role": "tool", "tool_call_id": tool_id, "content": "/workspace"},
            ]
            assert (
                call(
                    proxy,
                    path="/v1/chat/completions",
                    body=json.dumps(request).encode(),
                )[0]
                == 200
            )
            replay = json.loads(received[-1]["body"])["messages"]
            assert replay[-2]["thinking"] == "plan"
            assert "reasoning_content" not in replay[-2]
            assert replay[-2]["tool_calls"][0]["function"]["arguments"] == {
                "command": "pwd"
            }
            assert replay[-1] == {
                "role": "tool",
                "tool_call_id": tool_id,
                "tool_name": "bash",
                "content": "/workspace",
            }
        finally:
            proxy.stop()


def test_untouched_history_versions_and_tiers_never_pool():
    import report

    rows = [
        {
            "model_tag": "m",
            "harness": "pi",
            "task_pack": "coding-python",
            "task_pack_version": str(v),
            "task": "create_file",
            "status": status,
            "wall_time_s": 10,
        }
        for v, status in [(1, "pass"), (2, "fail")]
    ]
    rows += [
        {
            "model_tag": "m",
            "harness": "pi",
            "task_pack": "coding-python-ladder",
            "task_pack_version": "1",
            "task": f"t{i}_case",
            "status": "pass",
            "wall_time_s": 30,
        }
        for i in (1, 2)
    ]
    cells = report._aggregate(rows)["cells"]
    assert len(cells) == 4
    assert {(c["pack"], c["pack_version"], c["tier"]) for c in cells} == {
        ("coding-python", "1", "T0"),
        ("coding-python", "2", "T0"),
        ("coding-python-ladder", "1", "T1"),
        ("coding-python-ladder", "1", "T2"),
    }
    assert (
        next(
            c
            for c in cells
            if c["pack"] == "coding-python" and c["pack_version"] == "2"
        )["pass_fraction"]
        == 0
    )


def test_seconds_per_pass_charges_failed_attempts():
    import report

    rows = [
        {"model_tag": "m", "harness": "pi", "status": "pass", "wall_time_s": 10},
        {"model_tag": "m", "harness": "pi", "status": "fail", "wall_time_s": 50},
    ]
    c = report._build_cell(("m", "pi"), rows)
    assert c["seconds_per_pass"] == 60 and c["pass_fraction"] == 0.5
    assert c["interval"][0] < 0.5 < c["interval"][1]


def test_mlx_context_records_verified_default_instead_of_requested_value(
    monkeypatch, tmp_path
):
    import runner
    from config import ModelEntry

    entry = ModelEntry(
        "daily",
        "daily",
        "local",
        context_length=64000,
        temperature=0.7,
        thinking="on",
        max_tokens=1024,
    )
    monkeypatch.setattr(
        runner.ollamaapi,
        "post_json",
        lambda *args, **kwargs: {
            "details": {"format": "safetensors"},
            "parameters": "num_ctx 64000\n",
            "thinking": {"values": [False, True]},
        },
    )
    monkeypatch.setattr(
        runner.ollamaapi,
        "fetch_json",
        lambda *args, **kwargs: {
            "models": [{"name": "daily:latest", "context_length": 64000}]
        },
    )
    settings, defaults, notes = runner._runtime_settings(entry, "http://unused")
    assert settings == {
        "context_length": 64000,
        "max_tokens": 1024,
        "temperature": 0.7,
        "thinking": True,
        "sampling": {"temperature": 0.7},
    }
    assert defaults == {"context_length": 64000}
    assert notes == ["context_override=not-applied:mlx-ignores-num_ctx,default=64000"]
    sent = native_request({"model": "daily", "messages": []}, settings)
    assert sent["options"]["num_ctx"] == 64000


def test_gguf_context_is_sent_as_a_real_override(monkeypatch):
    import runner
    from config import ModelEntry

    monkeypatch.setattr(
        runner.ollamaapi,
        "post_json",
        lambda *args, **kwargs: {
            "details": {"format": "gguf"},
            "thinking": {"values": ["low", "medium", "high"]},
        },
    )
    settings, defaults, notes = runner._runtime_settings(
        ModelEntry("m", "m", "local", context_length=4096, thinking="low"),
        "http://unused",
    )
    assert settings["context_length"] == 4096 and settings["thinking"] == "low"
    assert defaults == {} and notes == []


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(
    "thinking,context", [(False, 4096), ("low", 4096), (True, None)]
)
def test_anthropic_native_settings_and_tool_replay(stream, thinking, context):
    from test_proxy import chunked_responder, content_length_responder

    answer = {
        "message": {
            "thinking": "check",
            "content": "working",
            "tool_calls": [
                {
                    "function": {
                        "name": "write",
                        "arguments": {"path": "out", "content": "ok"},
                    }
                }
            ],
        },
        "done": True,
        "prompt_eval_count": 12,
        "eval_count": 7,
    }
    pieces = [
        {"message": {"thinking": "ch"}, "done": False},
        {"message": {"thinking": "eck"}, "done": False},
        {"message": {"content": "work"}, "done": False},
        {"message": {"content": "ing"}, "done": False},
        {"message": {"tool_calls": answer["message"]["tool_calls"]}, "done": False},
        dict(answer, message={}),
    ]
    responder = (
        chunked_responder([(json.dumps(item) + "\n").encode() for item in pieces])
        if stream
        else content_length_responder(json.dumps(answer).encode())
    )
    with stub_upstream(responder) as (port, received):
        proxy = LoggingProxy(f"http://127.0.0.1:{port}", free_port())
        proxy.request_settings = {
            "thinking": thinking,
            "context_length": context,
            "temperature": 0.2,
        }
        proxy.start()
        try:
            request = {
                "model": "m",
                "stream": stream,
                "max_tokens": 99,
                "top_p": 0.8,
                "top_k": 30,
                "stop_sequences": ["halt"],
                "system": [{"type": "text", "text": "guide"}],
                "messages": [
                    {"role": "user", "content": [{"type": "text", "text": "hello"}]}
                ],
                "tools": [
                    {
                        "name": "write",
                        "description": "write output",
                        "input_schema": {
                            "type": "object",
                            "properties": {"path": {"type": "string"}},
                        },
                    }
                ],
            }
            status, body = call(
                proxy, path="/v1/messages", body=json.dumps(request).encode()
            )
            assert status == 200
            sent = json.loads(received[0]["body"])
            assert received[0]["path"] == "/api/chat"
            assert sent["think"] == thinking
            assert sent["options"] == {
                "temperature": 0.2,
                "num_predict": 99,
                "top_p": 0.8,
                "top_k": 30,
                "stop": ["halt"],
                **({"num_ctx": 4096} if context else {}),
            }
            assert sent["messages"] == [
                {"role": "system", "content": "guide"},
                {"role": "user", "content": "hello"},
            ]
            assert (
                sent["tools"][0]["function"]["parameters"]
                == request["tools"][0]["input_schema"]
            )
            if stream:
                events = [
                    json.loads(line[6:])
                    for line in body.decode().splitlines()
                    if line.startswith("data: ")
                ]
                assert (
                    events[0]["type"] == "message_start"
                    and events[-1]["type"] == "message_stop"
                )
                starts = [
                    event for event in events if event["type"] == "content_block_start"
                ]
                assert [event["content_block"]["type"] for event in starts] == [
                    "thinking",
                    "text",
                    "tool_use",
                ]
                deltas = [
                    event["delta"]
                    for event in events
                    if event["type"] == "content_block_delta"
                ]
                assert (
                    "".join(
                        delta["thinking"]
                        for delta in deltas
                        if delta["type"] == "thinking_delta"
                    )
                    == "check"
                )
                assert (
                    "".join(
                        delta["text"]
                        for delta in deltas
                        if delta["type"] == "text_delta"
                    )
                    == "working"
                )
                tool = starts[-1]["content_block"]
                tool["input"] = json.loads(
                    next(
                        delta["partial_json"]
                        for delta in deltas
                        if delta["type"] == "input_json_delta"
                    )
                )
                final = events[-2]
                assert final["delta"]["stop_reason"] == "tool_use"
                assert final["usage"] == {"input_tokens": 12, "output_tokens": 7}
                replay = [
                    {"type": "thinking", "thinking": "check", "signature": ""},
                    {"type": "text", "text": "working"},
                    tool,
                ]
            else:
                message = json.loads(body)
                assert (
                    message["type"] == "message"
                    and message["stop_reason"] == "tool_use"
                )
                assert message["usage"] == {"input_tokens": 12, "output_tokens": 7}
                replay = message["content"]
                tool = replay[-1]
            request["messages"] += [
                {"role": "assistant", "content": replay},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": tool["id"],
                            "content": [{"type": "text", "text": "written"}],
                        }
                    ],
                },
            ]
            assert (
                call(proxy, path="/v1/messages", body=json.dumps(request).encode())[0]
                == 200
            )
            history = json.loads(received[1]["body"])["messages"]
            assert history[-2] == {
                "role": "assistant",
                "content": "working",
                "thinking": "check",
                "tool_calls": [
                    {
                        "id": tool["id"],
                        "function": {
                            "name": "write",
                            "arguments": {"path": "out", "content": "ok"},
                        },
                    }
                ],
            }
            assert history[-1] == {
                "role": "tool",
                "tool_name": "write",
                "tool_call_id": tool["id"],
                "content": "written",
            }
            assert proxy.applied_settings == {
                "thinking",
                "temperature",
                *({"context_length"} if context else set()),
            }
            assert proxy.metrics.snapshot()["prompt_tokens"] == 24
        finally:
            proxy.stop()


@pytest.mark.parametrize(
    "stream,done_reason,expected",
    [
        (False, "length", "max_tokens"),
        (True, "length", "max_tokens"),
        (False, "stop", "end_turn"),
        (True, "stop", "end_turn"),
    ],
)
def test_anthropic_native_completion_reasons(stream, done_reason, expected):
    from test_proxy import content_length_responder

    answer = {
        "message": {"content": "answer"},
        "done": True,
        "done_reason": done_reason,
        "prompt_eval_count": 3,
        "eval_count": 2,
    }
    with stub_upstream(content_length_responder(json.dumps(answer).encode())) as (
        port,
        _,
    ):
        proxy = LoggingProxy(f"http://127.0.0.1:{port}", free_port())
        proxy.request_settings = {"temperature": 0.2}
        proxy.start()
        try:
            status, body = call(
                proxy,
                path="/v1/messages",
                body=json.dumps(
                    {"model": "m", "stream": stream, "messages": []}
                ).encode(),
            )
            assert status == 200
            if stream:
                events = [
                    json.loads(line[6:])
                    for line in body.decode().splitlines()
                    if line.startswith("data: ")
                ]
                assert events[-2]["delta"]["stop_reason"] == expected
            else:
                assert json.loads(body)["stop_reason"] == expected
        finally:
            proxy.stop()


@pytest.mark.parametrize("path", ["/v1/chat/completions", "/v1/messages"])
def test_native_bridge_rejections_leave_settings_unapplied(path):
    def rejected(handler):
        handler.send_response(400)
        handler.send_header("Content-Length", "2")
        handler.end_headers()
        handler.wfile.write(b"{}")

    with stub_upstream(rejected) as (port, received):
        proxy = LoggingProxy(f"http://127.0.0.1:{port}", free_port())
        proxy.request_settings = {
            "thinking": False,
            "context_length": 4096,
            "temperature": 0.7,
        }
        proxy.start()
        try:
            status, _ = call(proxy, path=path, body=b'{"model":"m","messages":[]}')
            assert status == 400 and received[0]["path"] == "/api/chat"
            assert proxy.applied_settings == set()
        finally:
            proxy.stop()


def test_anthropic_unsupported_blocks_reject_before_upstream():
    from test_proxy import content_length_responder

    with stub_upstream(content_length_responder(b"{}")) as (port, received):
        proxy = LoggingProxy(f"http://127.0.0.1:{port}", free_port())
        proxy.request_settings = {"temperature": 0.2}
        proxy.start()
        try:
            status, body = call(
                proxy,
                path="/v1/messages",
                body=json.dumps(
                    {
                        "model": "m",
                        "messages": [
                            {
                                "role": "user",
                                "content": [{"type": "image", "source": {}}],
                            }
                        ],
                    }
                ).encode(),
            )
            assert status == 400
            assert json.loads(body)["error"]["type"] == "invalid_request_error"
            assert received == [] and proxy.applied_settings == set()
            assert (
                call(
                    proxy,
                    path="/v1/messages/count_tokens",
                    body=b'{"model":"m","messages":[]}',
                )[0]
                == 200
            )
            assert received[0]["path"] == "/v1/messages/count_tokens"
        finally:
            proxy.stop()


@pytest.mark.parametrize(
    "provider,level,reasoning",
    [
        ("ollama", "off", {"effort": "none"}),
        ("ollama", "none", {"effort": "none"}),
        ("ollama", False, {"effort": "none"}),
        ("ollama", "high", {"effort": "high"}),
        ("openrouter", "off", {"enabled": False}),
        ("openrouter", "high", {"effort": "high"}),
    ],
)
def test_cloud_reasoning_uses_provider_contract(provider, level, reasoning):
    from test_proxy import content_length_responder

    with stub_upstream(content_length_responder(b"{}")) as (port, received):
        proxy = LoggingProxy(f"http://127.0.0.1:{port}", free_port())
        proxy.native_settings = False
        proxy.reasoning_provider = provider
        proxy.request_settings = {"thinking": level}
        proxy.start()
        try:
            assert (
                call(
                    proxy,
                    path="/v1/chat/completions",
                    body=b'{"model":"m","messages":[]}',
                )[0]
                == 200
            )
            assert received[0]["path"] == "/v1/chat/completions"
            assert json.loads(received[0]["body"])["reasoning"] == reasoning
            assert proxy.applied_settings == {"thinking"}
        finally:
            proxy.stop()


@pytest.mark.parametrize(
    "path", ["/api/chat", "/api/generate", "/v1/chat/completions", "/v1/messages"]
)
@pytest.mark.parametrize(
    "requested,values,expected",
    [
        ("off", [False, True], False),
        ("none", [False, True], False),
        ("medium", [False, True], True),
        ("high", ["low", "medium", "high"], "high"),
        ("unknown", ["low", "medium", "high"], None),
    ],
)
def test_cloud_settings_resolve_before_either_ollama_transport(
    monkeypatch, path, requested, values, expected
):
    import runner
    from config import ModelEntry

    key = "EVAL_SETTINGS_TEST_KEY"
    monkeypatch.setenv(key, "test-secret")

    def responder(handler):
        if handler.path == "/api/show":
            payload = json.dumps({"thinking": {"values": values}}).encode()
            status = 200
        else:
            obj = json.loads(received[-1]["body"])
            if path.startswith("/api/"):
                valid = obj.get("think") == expected and type(obj.get("think")) is type(
                    expected
                )
            elif path.endswith("/messages"):
                if isinstance(expected, bool):
                    valid = obj.get("thinking") == (
                        {"type": "enabled", "budget_tokens": 1024}
                        if expected
                        else {"type": "disabled"}
                    )
                else:
                    valid = "thinking" not in obj and obj.get("output_config") == {
                        "effort": expected
                    }
            else:
                valid = obj.get("reasoning") == {
                    "effort": "none"
                    if expected is False
                    else "medium"
                    if expected is True
                    else expected
                }
            payload = json.dumps(
                {
                    "message": {"content": "done"},
                    "done": True,
                    "prompt_eval_count": 2,
                    "eval_count": 1,
                    "usage": {"prompt_tokens": 2, "completion_tokens": 1},
                }
            ).encode()
            status = 200 if valid else 400
        handler.send_response(status)
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    with stub_upstream(responder) as (port, received):
        upstream = f"http://127.0.0.1:{port}"
        entry = ModelEntry(
            "cloud",
            "m",
            "ollama-cloud",
            thinking=requested,
            temperature=0.2,
            upstream=upstream,
            api_key_env=key,
            free_tier=True,
        )
        if expected is None:
            with pytest.raises(RuntimeError, match="unsupported thinking setting"):
                runner._runtime_settings(entry, upstream)
            assert [request["path"] for request in received] == ["/api/show"]
            return
        settings, defaults, notes = runner._runtime_settings(entry, upstream)
        assert settings["thinking"] == expected
        assert defaults == {}
        assert notes == []
        proxy = LoggingProxy(
            upstream, free_port(), extra_headers={"Authorization": "Bearer test-secret"}
        )
        proxy.native_settings = False
        proxy.reasoning_provider = "ollama-cloud"
        proxy.request_settings = settings
        proxy.start()
        try:
            request = {"model": "m", "messages": [], "prompt": "hello"}
            if path.endswith("/messages"):
                request["thinking"] = {
                    "type": "disabled" if expected is True else "enabled"
                }
                request["output_config"] = {"effort": "low"}
            status, _ = call(proxy, path=path, body=json.dumps(request).encode())
            assert status == 200
            sent = json.loads(received[-1]["body"])
            assert received[-1]["headers"]["Authorization"] == "Bearer test-secret"
            assert all(
                request["headers"]["Authorization"] == "Bearer test-secret"
                for request in received
            )
            if path.startswith("/api/"):
                assert sent["think"] == expected
                assert type(sent["think"]) is type(expected)
            elif path.endswith("/messages"):
                if isinstance(expected, bool):
                    assert sent["thinking"] == (
                        {"type": "enabled", "budget_tokens": 1024}
                        if expected
                        else {"type": "disabled"}
                    )
                else:
                    assert "thinking" not in sent
                    assert sent["output_config"] == {"effort": expected}
            else:
                assert sent["reasoning"] == {
                    "effort": "none"
                    if expected is False
                    else "medium"
                    if expected is True
                    else expected
                }
            assert proxy.applied_settings == {"temperature", "thinking"}
        finally:
            proxy.stop()


def test_cloud_anthropic_rejected_settings_remain_unapplied():
    def rejected(handler):
        handler.send_response(400)
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    with stub_upstream(rejected) as (port, received):
        proxy = LoggingProxy(f"http://127.0.0.1:{port}", free_port())
        proxy.native_settings = False
        proxy.reasoning_provider = "ollama-cloud"
        proxy.request_settings = {"temperature": 0.2, "thinking": False}
        proxy.start()
        try:
            assert (
                call(proxy, path="/v1/messages", body=b'{"model":"m","messages":[]}')[0]
                == 400
            )
            assert received[0]["path"] == "/v1/messages"
            assert json.loads(received[0]["body"])["thinking"] == {"type": "disabled"}
            assert proxy.applied_settings == set()
        finally:
            proxy.stop()


def test_cloud_unavailable_capabilities_do_not_claim_thinking(monkeypatch):
    import runner
    from config import ModelEntry

    def unavailable(*args, **kwargs):
        raise OSError("metadata unavailable")

    monkeypatch.setattr(runner.ollamaapi, "post_json", unavailable)
    with pytest.raises(RuntimeError, match="requested settings cannot be confirmed"):
        runner._runtime_settings(
            ModelEntry(
                "cloud", "m", "ollama-cloud", thinking="high", context_length=4096
            ),
            "http://unused",
        )


@pytest.mark.parametrize("requested", ["off", "none"])
@pytest.mark.parametrize("values", [[True], ["low", "medium", "high"]])
def test_local_unsupported_disabling_does_not_enable_thinking(
    monkeypatch, requested, values
):
    import runner
    from config import ModelEntry

    monkeypatch.setattr(
        runner.ollamaapi,
        "post_json",
        lambda *args, **kwargs: {"thinking": {"values": values}},
    )
    with pytest.raises(RuntimeError, match="unsupported thinking setting"):
        runner._runtime_settings(
            ModelEntry("local", "m", "local", thinking=requested), "http://unused"
        )


@pytest.mark.parametrize("path", ["/v1/chat/completions", "/v1/messages"])
def test_native_proxy_records_actual_applied_max_tokens(path):
    from test_proxy import content_length_responder

    answer = {
        "message": {"content": "done"},
        "done": True,
        "prompt_eval_count": 3,
        "eval_count": 2,
    }
    with stub_upstream(content_length_responder(json.dumps(answer).encode())) as (
        port,
        received,
    ):
        proxy = LoggingProxy(f"http://127.0.0.1:{port}", free_port())
        proxy.request_settings = {"max_tokens": 49152}
        proxy.start()
        try:
            for client_limit in (8192, 16384, 64000):
                request = {
                    "model": "m",
                    "max_tokens": client_limit,
                    "stream": False,
                    "messages": [{"role": "user", "content": "work"}],
                }
                status, _ = call(proxy, path=path, body=json.dumps(request).encode())
                assert status == 200
            assert [
                json.loads(req["body"])["options"]["num_predict"] for req in received
            ] == [8192, 16384, 49152]
            assert proxy.applied_max_tokens == [8192, 16384, 49152]
            assert "max_tokens" in proxy.applied_settings
        finally:
            proxy.stop()


@pytest.mark.parametrize(
    "path, body, check",
    [
        (
            "/api/chat",
            {"model": "m", "messages": [], "options": {"num_predict": 16384}},
            lambda sent: sent["options"]["num_predict"],
        ),
        (
            "/v1/chat/completions",
            {"model": "m", "messages": [], "max_tokens": 16384},
            lambda sent: sent["max_tokens"],
        ),
        (
            "/v1/chat/completions",
            {"model": "m", "messages": [], "max_completion_tokens": 16384},
            lambda sent: sent["max_completion_tokens"],
        ),
        (
            "/v1/messages",
            {"model": "m", "messages": [], "max_tokens": 16384},
            lambda sent: sent["max_tokens"],
        ),
    ],
)
def test_passthrough_proxy_records_actual_applied_max_tokens(path, body, check):
    from test_proxy import content_length_responder

    with stub_upstream(
        content_length_responder(b'{"usage":{"prompt_tokens":3,"completion_tokens":2}}')
    ) as (port, received):
        proxy = LoggingProxy(f"http://127.0.0.1:{port}", free_port())
        proxy.native_settings = False
        proxy.request_settings = {"max_tokens": 49152}
        proxy.start()
        try:
            status, _ = call(proxy, path=path, body=json.dumps(body).encode())
            assert status == 200
            assert check(json.loads(received[0]["body"])) == 16384
            assert proxy.applied_max_tokens == [16384]
            assert "max_tokens" in proxy.applied_settings
        finally:
            proxy.stop()


def test_rejected_request_does_not_record_applied_max_tokens():
    def rejected(handler):
        handler.send_response(400)
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    with stub_upstream(rejected) as (port, _):
        proxy = LoggingProxy(f"http://127.0.0.1:{port}", free_port())
        proxy.request_settings = {"max_tokens": 49152}
        proxy.start()
        try:
            request = {
                "model": "m",
                "max_tokens": 16384,
                "stream": False,
                "messages": [{"role": "user", "content": "work"}],
            }
            status, _ = call(
                proxy, path="/v1/chat/completions", body=json.dumps(request).encode()
            )
            assert status == 400
            assert proxy.applied_max_tokens == []
            assert "max_tokens" not in proxy.applied_settings
        finally:
            proxy.stop()


def test_runner_reports_effective_max_tokens_when_client_sends_smaller_limit(
    tmp_path, monkeypatch
):
    import os
    import sys
    import types
    import config
    import publish_results
    import report
    import resultslog
    import runner
    import workspace
    from test_runner import make_pack, write_script

    tasks_dir = make_pack(tmp_path)
    models_toml = tmp_path / "models.toml"
    models_toml.write_text(
        '["toy-model"]\n'
        'tag = "toy-model:latest"\n'
        'backend = "local"\n'
        "context_length = 8192\n"
        "max_tokens = 49152\n"
        "temperature = 0.2\n"
    )
    results_path = tmp_path / "results.csv"

    # Seed an older row without applied_max_tokens to verify append-only compatibility.
    resultslog.append(
        results_path,
        {
            "run_id": "older-row",
            "timestamp": "2026-12-01T00:00:00Z",
            "model_tag": "older-model:latest",
            "backend_type": "local",
            "backend_name": "local",
            "harness": "fake",
            "task_pack": "toy-pack",
            "task_pack_version": "1",
            "task": "toy",
            "repetition_index": 0,
            "sampling_params": json.dumps(
                {"requested": {"max_tokens": 49152}, "effective": {"max_tokens": 49152}}
            ),
            "status": "pass",
        },
    )
    before_csv = results_path.read_text(encoding="utf-8")

    def upstream_responder(handler):
        if handler.path == "/api/show":
            payload = json.dumps({"details": {"format": "gguf"}}).encode()
        elif handler.path == "/api/tags":
            payload = json.dumps({"models": []}).encode()
        elif handler.path == "/api/ps":
            payload = json.dumps({"models": []}).encode()
        else:
            payload = json.dumps(
                {
                    "message": {"content": "READY"},
                    "done": True,
                    "prompt_eval_count": 10,
                    "eval_count": 5,
                }
            ).encode()
        handler.send_response(200)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(payload)))
        handler.end_headers()
        handler.wfile.write(payload)

    script = write_script(
        tmp_path,
        "harness.py",
        (
            "import json, os, urllib.request\n"
            "url = os.environ['EVAL_PROXY_URL'] + '/v1/chat/completions'\n"
            "for limit in (8192, 16384):\n"
            "    req = urllib.request.Request(\n"
            "        url,\n"
            "        json.dumps({\n"
            "            'model': 'toy-model:latest',\n"
            "            'messages': [{'role': 'user', 'content': 'go'}],\n"
            "            'stream': False,\n"
            "            'max_tokens': limit,\n"
            "        }).encode(),\n"
            "        {'Content-Type': 'application/json'},\n"
            "    )\n"
            "    with urllib.request.urlopen(req, timeout=5) as resp:\n"
            "        resp.read()\n"
            "open('output.txt', 'w').write('READY')\n"
        ),
    )

    adapters = {
        "fake": types.SimpleNamespace(
            command=lambda prompt, entry, proxy_url: (
                [sys.executable, str(script)],
                {**os.environ, "EVAL_PROXY_URL": proxy_url},
            ),
            version=lambda: "fake 1.0",
        )
    }
    monkeypatch.setattr(runner, "get_adapter", lambda name: adapters[name])
    monkeypatch.setattr(config, "HARNESSES", adapters)
    monkeypatch.setattr(runner, "PROXY_PORT", free_port())

    created = []
    real_create = workspace.create

    def track_create(task_obj):
        ws = real_create(task_obj)
        created.append(ws)
        return ws

    monkeypatch.setattr(workspace, "create", track_create)

    with stub_upstream(upstream_responder) as (upstream_port, received):
        monkeypatch.setattr(
            runner, "PROXY_UPSTREAM", f"http://127.0.0.1:{upstream_port}"
        )
        rc = runner.run(
            ["toy-model"],
            ["fake"],
            "toy-pack",
            models_toml=models_toml,
            tasks_dir=tasks_dir,
            results_path=results_path,
            keep_passing_workspaces=True,
        )
        assert rc == 0

        chat_requests = [
            json.loads(r["body"]) for r in received if r["path"] == "/api/chat"
        ]
        assert [r["options"]["num_predict"] for r in chat_requests] == [8192, 16384]

    settings_json = json.loads((created[0] / "settings.json").read_text())
    assert settings_json["requested"]["max_tokens"] == 49152
    assert settings_json["sent"]["max_tokens"] == 16384
    assert "max_tokens" in settings_json["applied"]
    assert settings_json["applied_max_tokens"] == {
        "configured": 49152,
        "max": 16384,
        "values": [8192, 16384],
    }

    after_csv = results_path.read_text(encoding="utf-8")
    is_append_only, added = publish_results._append_only(before_csv, after_csv)
    assert is_append_only is True
    assert len(added) == 1

    rows = resultslog.read(results_path)
    assert len(rows) == 2
    metadata = json.loads(rows[1]["sampling_params"])
    assert metadata["requested"]["max_tokens"] == 49152
    assert metadata["effective"]["max_tokens"] == 16384
    assert metadata["applied_max_tokens"] == {
        "configured": 49152,
        "max": 16384,
        "values": [8192, 16384],
    }

    import io
    import shutil
    buf = io.StringIO()
    assert report.run(path=results_path, out=buf, fmt="json") == 0
    report_payload = json.loads(buf.getvalue())
    new_cell = next(
        c for c in report_payload["cells"] if c["model_tag"] == "toy-model:latest"
    )
    assert new_cell["measurement"]["max_tokens"] == 16384
    shutil.rmtree(created[0], ignore_errors=True)
