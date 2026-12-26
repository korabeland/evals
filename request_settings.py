"""Apply one run's sampling settings without changing the installed model."""

import json


def resolve_thinking(info, requested):
    """Turn a requested thinking level into the value Ollama takes.

    `info` is the model's /api/show reply. None means the model does not
    support the request.
    """
    values = (info.get("thinking") or {}).get("values")
    if values is None:
        values = [False, True] if "thinking" in (info.get("capabilities") or []) else []
    if requested in ("off", "none"):
        return False if False in values else None
    if True in values and all(type(v) is bool for v in values):
        return True if requested in ("on", "low", "medium", "high") else None
    # Mixed lists (false, true, none, minimal ... max): "on" is plain true.
    if requested == "on" and True in values:
        return True
    return requested if requested in values else None


def native_request(obj, settings):
    messages = []
    tool_names = {}
    for original in obj.get("messages", []):
        message = dict(original)
        if "reasoning_content" in message:
            message["thinking"] = message.pop("reasoning_content")
        content = message.get("content")
        if isinstance(content, list):
            if any(
                not isinstance(part, dict) or part.get("type") != "text"
                for part in content
            ):
                raise ValueError("native settings bridge supports text content only")
            message["content"] = "".join(part.get("text", "") for part in content)
        if message.get("content") is None:
            message["content"] = ""
        # OpenAI encodes tool arguments as JSON text; native Ollama uses objects.
        if "tool_calls" in message:
            calls = []
            for call in message["tool_calls"]:
                function = dict(call["function"])
                if isinstance(function.get("arguments"), str):
                    function["arguments"] = json.loads(function["arguments"])
                if message.get("role") == "assistant" and call.get("id"):
                    tool_names[call["id"]] = function["name"]
                calls.append(
                    {
                        "function": function,
                        **({"id": call["id"]} if "id" in call else {}),
                    }
                )
            message["tool_calls"] = calls
        if message.get("role") == "tool":
            name = message.pop("name", None)
            name = (
                message.get("tool_name")
                or name
                or tool_names.get(message.get("tool_call_id"))
            )
            if not name:
                raise ValueError("tool result has no name or preceding tool call")
            message["tool_name"] = name
        messages.append(message)
    result = {
        "model": obj["model"],
        "messages": messages,
        "stream": obj.get("stream", False),
    }
    for key in ("tools", "format", "keep_alive"):
        if key in obj:
            result[key] = obj[key]
    options = dict(obj.get("options") or {})
    if "temperature" in obj:
        options["temperature"] = obj["temperature"]
    for source, target in (
        ("temperature", "temperature"),
        ("context_length", "num_ctx"),
    ):
        if settings.get(source) is not None:
            options[target] = settings[source]
    for source in ("max_tokens", "max_completion_tokens"):
        if source in obj:
            requested = obj[source]
            current = options.get("num_predict")
            options["num_predict"] = (
                min(requested, current) if current is not None else requested
            )
    for key in ("top_p", "top_k", "stop", "seed"):
        if key in obj:
            options[key] = obj[key]
    cap = settings.get("max_tokens")
    if cap is not None:
        options["num_predict"] = min(cap, options.get("num_predict", cap))
    # Local maker mode must also remove sampling injected by the harness.
    if "sampling" in settings:
        for key in (
            "temperature",
            "top_k",
            "top_p",
            "min_p",
            "presence_penalty",
            "repeat_penalty",
        ):
            options.pop(key, None)
        options.update(settings["sampling"])
        if settings.get("temperature") is not None:
            options["temperature"] = settings["temperature"]
    result["options"] = options
    if settings.get("thinking") is not None:
        result["think"] = settings["thinking"]
    return result


def openai_response(obj, model):
    message = obj.get("message", {})
    result = {"role": "assistant", "content": message.get("content", "")}
    if message.get("thinking"):
        result["reasoning_content"] = message["thinking"]
    if message.get("tool_calls"):
        result["tool_calls"] = [
            {
                "id": f"call_{i}",
                "type": "function",
                "index": i,
                "function": {
                    "name": c["function"]["name"],
                    "arguments": json.dumps(c["function"]["arguments"]),
                },
            }
            for i, c in enumerate(message["tool_calls"])
        ]
    return {
        "id": "eval-native",
        "object": "chat.completion",
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": result,
                "finish_reason": "tool_calls"
                if result.get("tool_calls")
                else "length"
                if obj.get("done_reason") == "length"
                else "stop",
            }
        ],
        "usage": {
            "prompt_tokens": obj.get("prompt_eval_count", 0),
            "completion_tokens": obj.get("eval_count", 0),
            "total_tokens": obj.get("prompt_eval_count", 0) + obj.get("eval_count", 0),
        },
    }


def anthropic_request(obj, settings):
    def text(content):
        if isinstance(content, str):
            return content
        if not isinstance(content, list) or any(
            not isinstance(part, dict) or part.get("type") != "text" for part in content
        ):
            raise ValueError(
                "native Anthropic bridge supports text tool results and system prompts only"
            )
        return "".join(part["text"] for part in content)

    choice = obj.get("tool_choice", {"type": "auto"})
    if choice.get("type") != "auto":
        raise ValueError("native Anthropic bridge supports automatic tool choice only")
    messages = []
    if obj.get("system"):
        messages.append({"role": "system", "content": text(obj["system"])})
    tool_names = {}
    for original in obj.get("messages", []):
        message = {"role": original["role"], "content": ""}
        blocks = original["content"]
        if isinstance(blocks, str):
            message["content"] = blocks
            messages.append(message)
            continue
        if not isinstance(blocks, list):
            raise ValueError("invalid Anthropic message content")
        for block in blocks:
            if not isinstance(block, dict):
                raise ValueError("invalid Anthropic content block")
            kind = block.get("type")
            if kind == "text":
                message["content"] += block["text"]
            elif kind == "thinking":
                message["thinking"] = message.get("thinking", "") + block["thinking"]
            elif kind == "tool_use":
                tool_names[block["id"]] = block["name"]
                message.setdefault("tool_calls", []).append(
                    {
                        "id": block["id"],
                        "function": {
                            "name": block["name"],
                            "arguments": block["input"],
                        },
                    }
                )
            elif kind == "tool_result":
                if (
                    message["content"]
                    or message.get("thinking")
                    or message.get("tool_calls")
                ):
                    messages.append(message)
                    message = {"role": original["role"], "content": ""}
                tool_id = block["tool_use_id"]
                if tool_id not in tool_names:
                    raise ValueError("tool result has no preceding tool use")
                messages.append(
                    {
                        "role": "tool",
                        "tool_name": tool_names[tool_id],
                        "tool_call_id": tool_id,
                        "content": text(block.get("content", "")),
                    }
                )
            else:
                raise ValueError(f"unsupported Anthropic content block: {kind}")
        if (
            message["content"]
            or message.get("thinking")
            or message.get("tool_calls")
            or not blocks
        ):
            messages.append(message)
    translated = {
        "model": obj["model"],
        "messages": messages,
        "stream": obj.get("stream", False),
    }
    if "tools" in obj:
        translated["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool.get("description", ""),
                    "parameters": tool["input_schema"],
                },
            }
            for tool in obj["tools"]
        ]
    for source, target in (
        ("max_tokens", "max_tokens"),
        ("stop_sequences", "stop"),
        ("top_p", "top_p"),
        ("top_k", "top_k"),
        ("temperature", "temperature"),
    ):
        if source in obj:
            translated[target] = obj[source]
    return native_request(translated, settings)


def anthropic_response(obj, model):
    import uuid

    message = obj.get("message", {})
    content = []
    if message.get("thinking"):
        content.append(
            {"type": "thinking", "thinking": message["thinking"], "signature": ""}
        )
    if message.get("content"):
        content.append({"type": "text", "text": message["content"]})
    for call in message.get("tool_calls", []):
        content.append(
            {
                "type": "tool_use",
                "id": "toolu_" + uuid.uuid4().hex,
                "name": call["function"]["name"],
                "input": call["function"]["arguments"],
            }
        )
    return {
        "id": "msg_" + uuid.uuid4().hex,
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_sequence": None,
        "stop_reason": "tool_use"
        if message.get("tool_calls")
        else "max_tokens"
        if obj.get("done_reason") == "length"
        else "end_turn",
        "usage": {
            "input_tokens": obj.get("prompt_eval_count", 0),
            "output_tokens": obj.get("eval_count", 0),
        },
    }


def anthropic_events(items, model):
    import uuid

    initial = anthropic_response({}, model)
    initial["stop_reason"] = None
    yield {"type": "message_start", "message": initial}
    index = 0
    active = None
    tool_count = 0
    last = {}

    def stop_block():
        if active == "thinking":
            yield {
                "type": "content_block_delta",
                "index": index,
                "delta": {"type": "signature_delta", "signature": ""},
            }
        yield {"type": "content_block_stop", "index": index}

    for item in items:
        last = item
        message = item.get("message", {})
        for kind, field, delta_type in (
            ("thinking", "thinking", "thinking_delta"),
            ("text", "content", "text_delta"),
        ):
            value = message.get(field)
            if not value:
                continue
            if active != kind:
                if active is not None:
                    yield from stop_block()
                    index += 1
                active = kind
                block = {"type": kind, "thinking" if kind == "thinking" else "text": ""}
                yield {
                    "type": "content_block_start",
                    "index": index,
                    "content_block": block,
                }
            yield {
                "type": "content_block_delta",
                "index": index,
                "delta": {
                    "type": delta_type,
                    "thinking" if kind == "thinking" else "text": value,
                },
            }
        for call in message.get("tool_calls", []):
            if active is not None:
                yield from stop_block()
                index += 1
                active = None
            yield {
                "type": "content_block_start",
                "index": index,
                "content_block": {
                    "type": "tool_use",
                    "id": "toolu_" + uuid.uuid4().hex,
                    "name": call["function"]["name"],
                    "input": {},
                },
            }
            yield {
                "type": "content_block_delta",
                "index": index,
                "delta": {
                    "type": "input_json_delta",
                    "partial_json": json.dumps(call["function"]["arguments"]),
                },
            }
            yield {"type": "content_block_stop", "index": index}
            index += 1
            tool_count += 1
    if active is not None:
        yield from stop_block()
    yield {
        "type": "message_delta",
        "delta": {
            "stop_reason": "tool_use"
            if tool_count
            else "max_tokens"
            if last.get("done_reason") == "length"
            else "end_turn",
            "stop_sequence": None,
        },
        "usage": {
            "input_tokens": last.get("prompt_eval_count", 0),
            "output_tokens": last.get("eval_count", 0),
        },
    }
    yield {"type": "message_stop"}
