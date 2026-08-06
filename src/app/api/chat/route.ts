import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { BackendError, sendChatMessage } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const { message, sessionId, context, allowImageGeneration, imageModel } = await request.json();
  if (typeof message !== "string" || !message.trim()) {
    return NextResponse.json({ error: "empty message" }, { status: 400 });
  }
  if (typeof sessionId !== "string" || !sessionId) {
    return NextResponse.json({ error: "missing sessionId" }, { status: 400 });
  }
  if (context !== undefined && typeof context !== "string") {
    return NextResponse.json({ error: "context must be a string" }, { status: 400 });
  }
  if (allowImageGeneration !== undefined && typeof allowImageGeneration !== "boolean") {
    return NextResponse.json({ error: "allowImageGeneration must be a boolean" }, { status: 400 });
  }
  if (imageModel !== undefined && (typeof imageModel !== "string" || imageModel.length > 160)) {
    return NextResponse.json({ error: "imageModel must be a short string" }, { status: 400 });
  }

  try {
    const result = await sendChatMessage(LOCAL_USER_ID, sessionId, message.trim(), context?.slice(0, 8000), {
      allowImageGeneration,
      imageModel: imageModel?.trim() || undefined,
    });
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "chat backend unreachable, try again in a sec" }, { status: 502 });
  }
}
