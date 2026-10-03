"""Apply one run's sampling settings without changing the installed model."""
import json


def native_request(obj, settings):
    messages = []
    for original in obj.get("messages", []):
        message = dict(original)
        content = message.get("content")
        if isinstance(content, list):
            if any(part.get("type") != "text" for part in content):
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
                calls.append({"function": function})
            message["tool_calls"] = calls
        messages.append(message)
    result = {"model": obj["model"], "messages": messages, "stream": obj.get("stream", False)}
    for key in ("tools", "format", "keep_alive"):
        if key in obj:
            result[key] = obj[key]
    options = dict(obj.get("options") or {})
    for source, target in (("temperature", "temperature"), ("context_length", "num_ctx")):
        if settings.get(source) is not None:
            options[target] = settings[source]
    for source, target in (("max_tokens", "num_predict"), ("top_p", "top_p"), ("stop", "stop"), ("seed", "seed")):
        if source in obj:
            options[target] = obj[source]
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
            {"id": f"call_{i}", "type": "function", "index": i,
             "function": {"name": c["function"]["name"],
                          "arguments": json.dumps(c["function"]["arguments"])}}
            for i, c in enumerate(message["tool_calls"])
        ]
    return {"id": "eval-native", "object": "chat.completion", "model": model,
            "choices": [{"index": 0, "message": result, "finish_reason": "tool_calls" if result.get("tool_calls") else "length" if obj.get("done_reason") == "length" else "stop"}],
            "usage": {"prompt_tokens": obj.get("prompt_eval_count", 0),
                      "completion_tokens": obj.get("eval_count", 0),
                      "total_tokens": obj.get("prompt_eval_count", 0) + obj.get("eval_count", 0)}}
