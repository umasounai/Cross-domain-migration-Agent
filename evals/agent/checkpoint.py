"""Safe progress writes and transient transport handling for evaluation runs."""

import json
from hashlib import sha256

from backend.agent.model import chat
from backend.agent.routing import SYSTEM


class ServiceInterrupted(Exception):
    """The transport failed before this sample could be scored."""


def evaluate_model(config, system, messages, tools=None, *, max_tokens):
    try:
        return chat(config, system, messages, tools, max_tokens=max_tokens)
    except OSError as exc:
        raise ServiceInterrupted(f"推理连接中断（{type(exc).__name__}）；已保留评测进度。") from None
    except RuntimeError as exc:
        if "模型连接失败或超时" in str(exc) or "模型接口返回 HTTP 5" in str(exc):
            raise ServiceInterrupted("推理服务暂不可用；已保留评测进度。") from None
        raise


def save_json(path, payload):
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def run_identity(dataset, model, max_tokens):
    data = json.dumps(dataset, ensure_ascii=False, sort_keys=True)
    return {"dataset_sha256": sha256(data.encode()).hexdigest(),
            "routing_prompt_sha256": sha256(SYSTEM.encode()).hexdigest(),
            "model": model, "max_tokens": max_tokens}
