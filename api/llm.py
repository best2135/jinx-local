import json
import re
import urllib.request
import urllib.error

from api.config import LOCAL_LLM_URL, LOCAL_LLM_TIMEOUT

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


def _call_local(history_turns, latest_message, system_prompt, model):
    """Call the local Ollama server's chat API. Blocking — wrap in asyncio.to_thread.
    Raises on connection failure, HTTP error, or an empty reply.

    `model` is the Ollama tag to use — the caller passes the persisted
    chat_model setting (see api/settings_store.py) rather than this module
    reading a fixed config constant, so a user can switch models from the
    Settings UI without restarting the API process.
    """
    payload = {
        "model": model,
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


def stream_local(history_turns, latest_message, system_prompt, model):
    """Same call as _call_local, but yields text chunks as Ollama produces them
    instead of blocking for the full reply. Blocking generator — consume it off
    the event loop (see api/main.py's /chat/stream, which runs it in a thread).

    Strips <think>...</think> spans the same way _call_local's regex does, but
    incrementally: `_pending` holds text that might be the start of a "<think>"
    tag until enough of it has arrived to tell either way.
    """
    global _local_think_supported
    payload = {
        "model": model,
        "messages": _chat_messages(history_turns, latest_message, system_prompt),
        "stream": True,
        "options": {"temperature": 0.9, "num_predict": 400},
    }
    if _local_think_supported:
        payload["think"] = False

    def _open(body):
        req = urllib.request.Request(
            f"{LOCAL_LLM_URL.rstrip('/')}/api/chat",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        return urllib.request.urlopen(req, timeout=LOCAL_LLM_TIMEOUT)

    try:
        resp = _open(payload)
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")
        if not (_local_think_supported and e.code == 400 and "think" in detail.lower()):
            raise
        _local_think_supported = False
        payload.pop("think", None)
        resp = _open(payload)

    in_think = False
    held = ""
    with resp:
        for raw_line in resp:
            line = raw_line.strip()
            if not line:
                continue
            chunk = json.loads(line)
            if chunk.get("done"):
                break
            content = (chunk.get("message") or {}).get("content") or ""
            if not content:
                continue

            held += content
            emit = ""
            while True:
                if in_think:
                    end = held.find("</think>")
                    if end == -1:
                        held = ""
                        break
                    held = held[end + len("</think>") :]
                    in_think = False
                    continue
                start = held.find("<think>")
                if start == -1:
                    break
                emit += held[:start]
                held = held[start + len("<think>") :]
                in_think = True

            if not in_think and held:
                # Hold back a tail that could still turn into "<think>" once more
                # content arrives, so we never emit half a tag.
                safe_len = len(held)
                for i in range(1, min(len(held), len("<think>")) + 1):
                    if "<think>".startswith(held[-i:]):
                        safe_len = len(held) - i
                        break
                emit += held[:safe_len]
                held = held[safe_len:]

            if emit:
                yield emit

    if not in_think and held:
        yield held
