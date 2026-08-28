import { describe, expect, it, vi } from "vitest";

import { consumeChatStream } from "./chat-stream";

function streamOf(chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      chunks.forEach((chunk) => controller.enqueue(encoder.encode(chunk)));
      controller.close();
    },
  });
}

describe("chat stream contract", () => {
  it("preserves status, token, intermediate, and completion events across chunks", async () => {
    const events: string[] = [];
    const reply = await consumeChatStream(
      streamOf([
        'data: {"status":"Checking whether tools are needed…"}\n\n',
        'data: {"token":"hello "}\n\n',
        'data: {"response_done":true,"reply":"hello world"}\n\n',
        'data: {"token":"world"}\n\n',
        'data: {"done":true,"reply":"hello world","model":"qwen"}\n\n',
      ]),
      {
        onEvent: (event) => events.push(event.kind),
      },
    );

    expect(events).toEqual(["status", "token", "message", "token", "complete"]);
    expect(reply.reply).toBe("hello world");
    expect(reply.model).toBe("qwen");
  });

  it("reports stream errors through the typed boundary", async () => {
    const onEvent = vi.fn();

    await expect(
      consumeChatStream(streamOf(['data: {"error":"local model unavailable"}\n\n']), { onEvent }),
    ).rejects.toMatchObject({ name: "JinxClientError", message: "local model unavailable" });
    expect(onEvent).toHaveBeenCalledWith(
      expect.objectContaining({ kind: "error", error: "local model unavailable" }),
    );
  });

  it("fails closed when the stream ends without a final answer", async () => {
    await expect(consumeChatStream(streamOf(['data: {"token":"partial"}\n\n']))).rejects.toMatchObject({
      name: "JinxClientError",
      message: "chat stream ended before the answer was ready",
    });
  });
});
