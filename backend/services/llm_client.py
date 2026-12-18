"""Compatibility entry point: legacy services also use managed context."""
from backend.agent.context import ContextBuilder
from backend.agent.model import chat
from backend.agent.store import Store, new_id


def call_llm(provider, model, key, url, prompt, system_instruction=""):
    store = Store()
    task = {"id": new_id("analysis"), "accountId": "analysis", "profile": {}, "topic": "", "constraints": [], "sources": []}
    context = ContextBuilder(store).build(task, "chat", prompt, budget=64000)
    context["system"] += "\n" + system_instruction
    artifact = store.artifact(task["accountId"], task["id"], "context", context)
    store.event(task["id"], "context", contextId=artifact["id"], **context["meta"])
    response = chat({"provider": provider, "modelName": model, "apiKey": key, "baseUrl": url}, context["system"], context["messages"])
    return response["content"]
