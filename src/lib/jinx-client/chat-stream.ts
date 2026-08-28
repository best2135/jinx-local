import { JinxClientError } from "./errors";
import type { ChatReply, ChatStreamEvent, ChatStreamHandlers } from "./types";

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : null;
}

function classifyEvent(raw: Record<string, unknown>): ChatStreamEvent {
  if (typeof raw.error === "string" && raw.error) {
    return { kind: "error", error: raw.error, raw };
  }
  if (raw.done === true && typeof raw.reply === "string") {
    return { kind: "complete", reply: raw as unknown as ChatReply, raw };
  }
  if (typeof raw.token === "string") {
    return { kind: "token", token: raw.token, raw };
  }
  if (typeof raw.status === "string") {
    return { kind: "status", status: raw.status, raw };
  }
  return { kind: "message", raw };
}

function emit(event: ChatStreamEvent, handlers: ChatStreamHandlers) {
  handlers.onEvent?.(event);
  if (event.kind === "status") handlers.onStatus?.(event.status);
  if (event.kind === "token") handlers.onToken?.(event.token);
}

/**
 * Consume Jinx's data-only SSE stream without exposing a Response or route
 * path to workspace code.  The adapter owns transport concerns while this
 * parser keeps status, token, tool, and completion events observable.
 */
export async function consumeChatStream(
  body: ReadableStream<Uint8Array>,
  handlers: ChatStreamHandlers = {},
): Promise<ChatReply> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let completed: ChatReply | null = null;

  function consumeBlock(block: string) {
    const payload = block
      .split(/\r?\n/)
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trimStart())
      .join("\n");
    if (!payload || payload === "[DONE]") return;

    let parsed: unknown;
    try {
      parsed = JSON.parse(payload);
    } catch {
      throw new JinxClientError("chat stream returned invalid event data", null);
    }
    const raw = asRecord(parsed);
    if (!raw) throw new JinxClientError("chat stream returned an invalid event", null);

    const event = classifyEvent(raw);
    emit(event, handlers);
    if (event.kind === "error") throw new JinxClientError(event.error, null);
    if (event.kind === "complete") completed = event.reply;
  }

  try {
    while (true) {
      const { value, done } = await reader.read();
      buffer += decoder.decode(value, { stream: !done });
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() ?? "";
      for (const block of blocks) consumeBlock(block);
      if (done) break;
    }
    if (buffer.trim()) consumeBlock(buffer);
  } finally {
    reader.releaseLock();
  }

  if (!completed) throw new JinxClientError("chat stream ended before the answer was ready", null);
  return completed;
}
