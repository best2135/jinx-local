import json
import re
import threading
import urllib.error
import urllib.request

from api.chat_visuals import attachment_context
from api.config import LOCAL_LLM_TIMEOUT, LOCAL_LLM_URL

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)

# Remember `think` rejections by model tag. A non-reasoning model must not
# disable the option for a different reasoning model in another conversation.
_think_unsupported_models: set[str] = set()
_think_support_lock = threading.Lock()


def _supports_think(model: str) -> bool:
    with _think_support_lock:
        return model not in _think_unsupported_models


def _mark_think_unsupported(model: str):
    with _think_support_lock:
        _think_unsupported_models.add(model)


def _chat_messages(history_turns, latest_message, system_prompt):
    """Build OpenAI-style messages from our internal history format.
    history_turns: list of {"role":"USER"/"CHATBOT","message":str} EXCLUDING latest.
    """
    messages = [{"role": "system", "content": system_prompt}]
    for turn in history_turns[-20:]:
        role = "user" if turn["role"] == "USER" else "assistant"
        content = turn["message"]
        if role == "assistant":
            content = f"{content}{attachment_context(turn.get('attachment'))}"
        messages.append({"role": role, "content": content})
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

    `model` is the Ollama tag resolved by the caller for this conversation.
    Legacy sessions can still resolve to the global chat_model setting; this
    module never reads a fixed config constant itself.
    """
    payload = {
        "model": model,
        "messages": _chat_messages(history_turns, latest_message, system_prompt),
        "stream": False,
        "options": {"temperature": 0.9, "num_predict": -1},
    }

    try_think = _supports_think(model)
    if try_think:
        # qwen3.5 is a reasoning model; we want the reply, not the monologue.
        try:
            body = _post_local({**payload, "think": False})
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            if e.code != 400 or "think" not in detail.lower():
                raise
            _mark_think_unsupported(model)
            print(f"Local LLM model {model!r} doesn't support `think`; disabling it: {detail[:200]}")
            body = _post_local(payload)
    else:
        body = _post_local(payload)

    text = _THINK_RE.sub("", (body.get("message") or {}).get("content") or "").strip()
    if not text:
        raise RuntimeError("local LLM returned an empty reply")
    return text


def generate_title(user_message: str, assistant_reply: str, model: str) -> str | None:
    """Ask the local model for a short conversation title from its opening
    exchange. Blocking — wrap in asyncio.to_thread. Returns None on any
    failure so callers can keep whatever title already exists (db.py's
    truncated-first-message fallback) instead of surfacing this to the user.
    """
    prompt = (
        "Write a short title (3-6 words, no quotes, no trailing punctuation) "
        "for a conversation that starts like this. Reply with only the title "
        "and nothing else.\n\n"
        f"User: {user_message[:500]}\n"
        f"Assistant: {assistant_reply[:500]}"
    )
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "options": {"temperature": 0.4, "num_predict": 24},
    }

    try:
        if _supports_think(model):
            try:
                body = _post_local({**payload, "think": False})
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")
                if e.code != 400 or "think" not in detail.lower():
                    raise
                _mark_think_unsupported(model)
                body = _post_local(payload)
        else:
            body = _post_local(payload)
    except Exception as e:
        print(f"[llm.generate_title] local llm failed: {e}")
        return None

    text = _THINK_RE.sub("", (body.get("message") or {}).get("content") or "").strip()
    text = text.splitlines()[0].strip() if text else ""
    text = text.strip("\"'“”‘’ ")[:60].strip()
    return text or None


def stream_local(history_turns, latest_message, system_prompt, model):
    """Same call as _call_local, but yields text chunks as Ollama produces them
    instead of blocking for the full reply. Blocking generator — consume it off
    the event loop (see api/main.py's /chat/stream, which runs it in a thread).

    Strips <think>...</think> spans the same way _call_local's regex does, but
    incrementally: `_pending` holds text that might be the start of a "<think>"
    tag until enough of it has arrived to tell either way.
    """
    payload = {
        "model": model,
        "messages": _chat_messages(history_turns, latest_message, system_prompt),
        "stream": True,
        "options": {"temperature": 0.9, "num_predict": -1},
    }
    try_think = _supports_think(model)
    if try_think:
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
        if not (try_think and e.code == 400 and "think" in detail.lower()):
            raise
        _mark_think_unsupported(model)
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
