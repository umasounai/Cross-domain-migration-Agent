"""Normalized messages, vision and native function calls for supported providers."""
import copy
import json
import urllib.error
import urllib.parse
import urllib.request

from backend.agent.store import new_id
from backend.agent.model_errors import rate_limit_error


DEFAULT_MODELS = {"openai": "gpt-4o-mini", "gemini": "gemini-2.5-flash", "anthropic": "claude-3-5-sonnet-latest", "deepseek": "deepseek-chat"}


def text_part(content):
    if isinstance(content, str):
        return content
    return "\n".join(p.get("text", "") for p in (content or []) if p.get("type") == "text")


def request_payload(config, system, messages, tools=None, max_tokens=4000):
    provider = config.get("provider")
    model = (config.get("modelName") or DEFAULT_MODELS.get(provider, "")).strip()
    key = (config.get("apiKey") or "").strip()
    base = (config.get("baseUrl") or "").rstrip("/")
    if provider not in {"openai", "deepseek", "custom", "gemini", "anthropic"}:
        raise ValueError("不支持的模型提供商")
    if not key or not model:
        raise ValueError("请配置 API Key 和模型名称")
    headers = {"Content-Type": "application/json"}
    if provider == "deepseek" and any(isinstance(m.get("content"), list) and any(p.get("type") == "image" for p in m["content"]) for m in messages):
        raise ValueError("当前 DeepSeek 适配仅支持文本观察，请选择 GUI 文本模式或配置支持视觉的模型")
    if provider in {"openai", "deepseek", "custom"}:
        endpoint = base or ("https://api.deepseek.com/chat/completions" if provider == "deepseek" else "https://api.openai.com/v1/chat/completions")
        if not endpoint.endswith("/chat/completions"):
            endpoint += "/chat/completions" if endpoint.endswith("/v1") or provider == "deepseek" else "/v1/chat/completions"
        headers["Authorization"] = "Bearer " + key
        normalized = []
        for msg in messages:
            item = {k: copy.deepcopy(v) for k, v in msg.items() if k in {"role", "content", "tool_calls", "tool_call_id"}}
            if isinstance(item.get("content"), list):
                item["content"] = [{"type": "image_url", "image_url": {"url": "data:"+p["mimeType"]+";base64,"+p["data"]}} if p["type"] == "image" else p for p in item["content"]]
            normalized.append(item)
        payload = {"model": model, "messages": [{"role": "system", "content": system}, *normalized], "max_tokens": max_tokens}
        if tools:
            payload["tools"] = [{"type": "function", "function": t} for t in tools]
        return endpoint, headers, payload
    if provider == "anthropic":
        endpoint = base or "https://api.anthropic.com/v1/messages"
        if not endpoint.endswith("/messages"):
            endpoint += "/messages" if endpoint.endswith("/v1") else "/v1/messages"
        headers.update({"x-api-key": key, "anthropic-version": "2023-06-01"})
        converted = []
        for msg in messages:
            role = msg["role"]
            if role == "tool":
                blocks = [{"type": "tool_result", "tool_use_id": msg["tool_call_id"], "content": msg["content"]}]
                role = "user"
            else:
                content = msg.get("content") or ""
                blocks = [{"type": "text", "text": content}] if isinstance(content, str) and content else []
                if isinstance(content, list):
                    blocks = [{"type": "image", "source": {"type": "base64", "media_type": p["mimeType"], "data": p["data"]}} if p["type"] == "image" else p for p in content]
                for call in msg.get("tool_calls", []):
                    blocks.append({"type": "tool_use", "id": call["id"], "name": call["function"]["name"], "input": json.loads(call["function"]["arguments"])})
            if not blocks:
                continue
            if converted and converted[-1]["role"] == role:
                converted[-1]["content"].extend(blocks)
            else:
                converted.append({"role": role, "content": blocks})
        payload = {"model": model, "system": system, "messages": converted, "max_tokens": max_tokens}
        if tools:
            payload["tools"] = [{"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools]
        return endpoint, headers, payload
    endpoint = (base or "https://generativelanguage.googleapis.com") + "/v1beta/models/" + urllib.parse.quote(model, safe="") + ":generateContent"
    headers["x-goog-api-key"] = key
    converted = []
    call_names = {}
    for msg in messages:
        role = "model" if msg["role"] == "assistant" else "user"
        if msg["role"] == "tool":
            parts = [{"functionResponse": {"name": call_names[msg["tool_call_id"]], "response": {"result": json.loads(msg["content"])}}}]
        elif msg.get("provider_parts"):
            # Preserve thoughtSignature on Gemini functionCall parts verbatim.
            parts = copy.deepcopy(msg["provider_parts"])
        else:
            content = msg.get("content") or ""
            parts = [{"text": content}] if isinstance(content, str) and content else []
            if isinstance(content, list):
                parts = [{"inlineData": {"mimeType": p["mimeType"], "data": p["data"]}} if p["type"] == "image" else {"text": p.get("text", "")} for p in content]
            parts += [{"functionCall": {"name": c["function"]["name"], "args": json.loads(c["function"]["arguments"])}} for c in msg.get("tool_calls", [])]
        for call in msg.get("tool_calls", []):
            call_names[call["id"]] = call["function"]["name"]
        if converted and converted[-1]["role"] == role:
            converted[-1]["parts"].extend(parts)
        else:
            converted.append({"role": role, "parts": parts})
    payload = {"systemInstruction": {"parts": [{"text": system}]}, "contents": converted, "generationConfig": {"maxOutputTokens": max_tokens}}
    if tools:
        payload["tools"] = [{"functionDeclarations": [{"name": t["name"], "description": t["description"], "parameters": t["parameters"]} for t in tools]}]
    return endpoint, headers, payload


def token_usage(usage):
    def first(*keys):
        return next((usage[key] for key in keys if type(usage.get(key)) is int and usage[key] >= 0), None)

    input_tokens = first("prompt_tokens", "input_tokens", "promptTokenCount")
    output_tokens = first("completion_tokens", "output_tokens", "candidatesTokenCount")
    total = first("total_tokens", "totalTokenCount")
    if total is None and input_tokens is not None and output_tokens is not None:
        total = input_tokens + output_tokens
    return {"inputTokens": input_tokens, "outputTokens": output_tokens, "totalTokens": total}


def parse_response(provider, data):
    parts = None
    calls = []
    if provider in {"openai", "deepseek", "custom"}:
        choice = (data.get("choices") or [{}])[0]
        if choice.get("finish_reason") == "length":
            raise ValueError("模型输出达到长度上限，稿件未保存；请缩短任务或提高输出预算")
        msg = choice.get("message", {})
        content = msg.get("content") or ""
        calls = msg.get("tool_calls") or []
        usage = data.get("usage", {})
    elif provider == "anthropic":
        if data.get("stop_reason") == "max_tokens":
            raise ValueError("模型输出达到长度上限，稿件未保存")
        blocks = data.get("content", [])
        content = "\n".join(b["text"] for b in blocks if b.get("type") == "text")
        calls = [{"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b["input"], ensure_ascii=False)}} for b in blocks if b.get("type") == "tool_use"]
        usage = data.get("usage", {})
    else:
        candidate = (data.get("candidates") or [{}])[0]
        if candidate.get("finishReason") == "MAX_TOKENS":
            raise ValueError("模型输出达到长度上限，稿件未保存")
        parts = candidate.get("content", {}).get("parts", [])
        content = "\n".join(p["text"] for p in parts if "text" in p and not p.get("thought"))
        calls = [{"id": new_id("call"), "type": "function", "function": {"name": p["functionCall"]["name"], "arguments": json.dumps(p["functionCall"].get("args", {}), ensure_ascii=False)}} for p in parts if "functionCall" in p]
        usage = data.get("usageMetadata", {})
    if not content and not calls:
        raise ValueError("模型没有返回文本或工具调用，可能被拦截或模型不支持当前请求")
    result = {"role": "assistant", "content": content, "tool_calls": calls, "usage": usage}
    if parts is not None:
        result["provider_parts"] = parts
    return result


def chat(config, system, messages, tools=None, max_tokens=4000):
    endpoint, headers, payload = request_payload(config, system, messages, tools, max_tokens)
    request = urllib.request.Request(endpoint, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise rate_limit_error(exc) from None
        # Provider error bodies sometimes echo credentials/URLs. Do not persist them.
        raise RuntimeError(f"模型接口返回 HTTP {exc.code}，请检查模型、地址、额度及工具/视觉支持") from None
    except (urllib.error.URLError, TimeoutError):
        raise RuntimeError("模型连接失败或超时，请检查接口地址和网络") from None
    return parse_response(config["provider"], data)
