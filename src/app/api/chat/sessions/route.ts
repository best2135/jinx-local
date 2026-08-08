import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { BackendError, createChatSession, listChatSessions } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";

export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const query = new URL(request.url).searchParams.get("q")?.trim() ?? "";
  if (query.length > 120) {
    return NextResponse.json({ error: "search query must be 120 characters or fewer" }, { status: 400 });
  }

  try {
    const result = await listChatSessions(LOCAL_USER_ID, query || undefined);
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "chat backend unreachable, try again in a sec" }, { status: 502 });
  }
}

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const body = (await request.json().catch(() => ({}))) as { model?: unknown };
  if (body.model !== undefined && typeof body.model !== "string") {
    return NextResponse.json({ error: "model must be a string" }, { status: 400 });
  }

  const model = typeof body.model === "string" ? body.model.trim() : undefined;

  try {
    const result = await createChatSession(LOCAL_USER_ID, model || undefined);
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "chat backend unreachable, try again in a sec" }, { status: 502 });
  }
}
