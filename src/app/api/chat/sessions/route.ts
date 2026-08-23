import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { createChatSession, listChatSessions } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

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
    return backendErrorResponse(err, "chat backend unreachable, try again in a sec");
  }
}

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const body = (await request.json().catch(() => ({}))) as {
    model?: unknown;
    workflow?: unknown;
    internetEnabled?: unknown;
    characterId?: unknown;
  };
  if (body.model !== undefined && typeof body.model !== "string") {
    return NextResponse.json({ error: "model must be a string" }, { status: 400 });
  }
  if (body.workflow !== undefined && typeof body.workflow !== "string") {
    return NextResponse.json({ error: "workflow must be a string" }, { status: 400 });
  }
  if (body.internetEnabled !== undefined && typeof body.internetEnabled !== "boolean") {
    return NextResponse.json({ error: "internetEnabled must be a boolean" }, { status: 400 });
  }
  if (body.characterId !== undefined && typeof body.characterId !== "string") {
    return NextResponse.json({ error: "characterId must be a string" }, { status: 400 });
  }

  const model = typeof body.model === "string" ? body.model.trim() : undefined;
  const workflow = typeof body.workflow === "string" ? body.workflow.trim() : undefined;
  if (workflow && !["general", "coding", "roleplay", "education"].includes(workflow)) {
    return NextResponse.json({ error: "unknown chat workflow" }, { status: 400 });
  }

  try {
    const result = await createChatSession(
      LOCAL_USER_ID,
      model || undefined,
      workflow || undefined,
      typeof body.internetEnabled === "boolean" ? body.internetEnabled : undefined,
      typeof body.characterId === "string" ? body.characterId : undefined,
    );
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "chat backend unreachable, try again in a sec");
  }
}
