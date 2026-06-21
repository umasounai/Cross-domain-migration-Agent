import json
import urllib.error
import urllib.request


def call_llm(provider, model, key, url, prompt, system_instruction=""):
    if provider == "mock":
        return json.dumps({
            "positioning": "测试定位：探讨核心领域或品牌定位",
            "persona": "测试人设：博主展现出的语气形象特征",
            "audience": "测试受众：核心目标群体和读者群画像",
            "content": "测试内容：主要探讨的话题和主题内容",
            "language": "测试语言：常用语气、句式和修辞等风格",
            "visual": "测试视觉：粗体高亮或表情符号的使用特点",
            "emotion": "测试情绪：让人产生什么情绪价值和感觉",
            "structure": ["步骤1", "步骤2", "步骤3"],
            "interaction": "测试互动：开头和结尾如何吸引和调动读者",
            "conversion": "测试转化：变现的路径与商业闭环机制",
        }, ensure_ascii=False)

    if not model:
        if provider == "gemini":
            model = "gemini-2.5-flash"
        elif provider == "openai":
            model = "gpt-4o-mini"
        elif provider == "anthropic":
            model = "claude-3-5-sonnet-latest"
        elif provider == "deepseek":
            model = "deepseek-chat"
        else:
            model = ""

    if provider == "gemini":
        base_url = url.rstrip("/") if url else "https://generativelanguage.googleapis.com"
        endpoint = f"{base_url}/v1beta/models/{model}:generateContent?key={key}"
        payload = {"contents": [{"parts": [{"text": f"{system_instruction}\n\n{prompt}"}]}]}
        headers = {"Content-Type": "application/json"}
    elif provider in ("openai", "deepseek", "custom"):
        endpoint = "https://api.deepseek.com/chat/completions" if provider == "deepseek" else "https://api.openai.com/v1/chat/completions"
        if provider == "custom":
            endpoint = url
        elif url:
            clean_url = url.rstrip("/")
            endpoint = clean_url if clean_url.endswith("/chat/completions") else (
                f"{clean_url}/v1/chat/completions" if provider == "openai" else f"{clean_url}/chat/completions"
            )
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_instruction},
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.7,
        }
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}"}
    elif provider == "anthropic":
        endpoint = url if url else "https://api.anthropic.com/v1/messages"
        payload = {
            "model": model,
            "max_tokens": 4000,
            "system": system_instruction,
            "messages": [{"role": "user", "content": prompt}],
        }
        headers = {
            "content-type": "application/json",
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
        }
    else:
        raise ValueError("Unsupported provider")

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8")
        try:
            err_json = json.loads(body)
            message = err_json.get("error", {}).get("message", body)
        except Exception:
            message = body
        raise RuntimeError(message)

    if provider == "gemini":
        return data["candidates"][0]["content"]["parts"][0]["text"]
    if provider in ("openai", "deepseek", "custom"):
        return data["choices"][0]["message"]["content"]
    return data["content"][0]["text"]
