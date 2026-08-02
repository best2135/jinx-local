import json
import re
import urllib.request
import urllib.error

from api.config import LOCAL_LLM_URL, LOCAL_LLM_MODEL, LOCAL_LLM_TIMEOUT

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)

# Flipped off permanently the first time the server rejects the `think` option,
# so non-reasoning local models still work without a per-call retry.
_local_think_supported = True


def _chat_messages(history_turns, latest_message, system_prompt):
    """Build OpenAI-style messages from our internal history format.
    history_turns: list of {"role":"USER"/"CHATBOT","message":str} EXCLUDING latest.
    """
    messages = [{"role": "system", "content": system_prompt}]
    for turn in history_turns[-20:]:
        role = "user" if turn["role"] == "USER" else "assistant"
        messages.append({"role": role, "content": turn["message"]})
    messages.append({"role": "user", "content": latest_message})
    return messages


def _post_local(payload):
    req = urllib.request.Request(
        f"{LOCAL_LLM_URL.rstrip('/')}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=LOCAL_LLM_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def local_llm_status():
    """Probe the local server. Returns (ok: bool, detail: str) — never raises.
    Used at startup so the logs say up front whether the local model is live.
    """
    try:
        req = urllib.request.Request(f"{LOCAL_LLM_URL.rstrip('/')}/api/tags")
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return False, f"unreachable ({e})"

    names = [m.get("name", "") for m in body.get("models", [])]
    if LOCAL_LLM_MODEL not in names:
        return False, f"model not pulled — server has: {', '.join(names) or 'nothing'}"
    return True, f"{len(names)} model(s) available"


def _call_local(history_turns, latest_message, system_prompt):
    """Call the local Ollama server's chat API. Blocking — wrap in asyncio.to_thread.
    Raises on connection failure, HTTP error, or an empty reply.
    """
    payload = {
        "model": LOCAL_LLM_MODEL,
        "messages": _chat_messages(history_turns, latest_message, system_prompt),
        "stream": False,
        "options": {"temperature": 0.9, "num_predict": 400},
    }

    global _local_think_supported
    if _local_think_supported:
        # qwen3.5 is a reasoning model; we want the reply, not the monologue.
        try:
            body = _post_local({**payload, "think": False})
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            if e.code != 400 or "think" not in detail.lower():
                raise
            _local_think_supported = False
            print(f"Local LLM doesn't support `think` — disabling it: {detail[:200]}")
            body = _post_local(payload)
    else:
        body = _post_local(payload)

    text = _THINK_RE.sub("", (body.get("message") or {}).get("content") or "").strip()
    if not text:
        raise RuntimeError("local LLM returned an empty reply")
    return text
