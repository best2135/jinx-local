import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import {
  branchChatSession,
  deleteChatSession,
  getSessionMessages,
  updateChatSession,
} from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

export async function GET(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const { id } = await params;

  try {
    const result = await getSessionMessages(id, LOCAL_USER_ID);
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "chat backend unreachable, try again in a sec");
  }
}

export async function DELETE(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const { id } = await params;

  try {
    await deleteChatSession(id, LOCAL_USER_ID);
    return NextResponse.json({ ok: true });
  } catch (err) {
    return backendErrorResponse(err, "chat backend unreachable, try again in a sec");
  }
}

export async function PATCH(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const body = (await request.json().catch(() => ({}))) as {
    model?: unknown;
    title?: unknown;
    pinned?: unknown;
    workflow?: unknown;
    internetEnabled?: unknown;
    characterId?: unknown;
    temperature?: unknown;
    maxOutputTokens?: unknown;
  };
  if (body.model !== undefined && typeof body.model !== "string") {
    return NextResponse.json({ error: "model must be a string" }, { status: 400 });
  }
  if (body.title !== undefined && typeof body.title !== "string") {
    return NextResponse.json({ error: "title must be a string" }, { status: 400 });
  }
  if (body.pinned !== undefined && typeof body.pinned !== "boolean") {
    return NextResponse.json({ error: "pinned must be a boolean" }, { status: 400 });
  }
  if (body.workflow !== undefined && typeof body.workflow !== "string") {
    return NextResponse.json({ error: "workflow must be a string" }, { status: 400 });
  }
  if (body.internetEnabled !== undefined && typeof body.internetEnabled !== "boolean") {
    return NextResponse.json({ error: "internetEnabled must be a boolean" }, { status: 400 });
  }
  if (body.characterId !== undefined && body.characterId !== null && typeof body.characterId !== "string") {
    return NextResponse.json({ error: "characterId must be a string or null" }, { status: 400 });
  }
  if (
    body.temperature !== undefined &&
    (typeof body.temperature !== "number" || !Number.isFinite(body.temperature) || body.temperature < 0 || body.temperature > 2)
  ) {
    return NextResponse.json({ error: "temperature must be between 0 and 2" }, { status: 400 });
  }
  if (
    body.maxOutputTokens !== undefined &&
    (typeof body.maxOutputTokens !== "number" ||
      !Number.isInteger(body.maxOutputTokens) ||
      (body.maxOutputTokens !== -1 && (body.maxOutputTokens < 64 || body.maxOutputTokens > 4096)))
  ) {
    return NextResponse.json({ error: "maxOutputTokens must be -1 or between 64 and 4096" }, { status: 400 });
  }

  const model = typeof body.model === "string" ? body.model.trim() : undefined;
  const title = typeof body.title === "string" ? body.title.trim() : undefined;
  const workflow = typeof body.workflow === "string" ? body.workflow.trim() : undefined;
  if (body.model !== undefined && !model) {
    return NextResponse.json({ error: "model cannot be empty" }, { status: 400 });
  }
  if (body.title !== undefined && !title) {
    return NextResponse.json({ error: "title cannot be empty" }, { status: 400 });
  }
  if (body.workflow !== undefined && !["general", "coding", "roleplay", "education"].includes(workflow ?? "")) {
    return NextResponse.json({ error: "unknown chat workflow" }, { status: 400 });
  }
  if (title && title.length > 120) {
    return NextResponse.json({ error: "title must be 120 characters or fewer" }, { status: 400 });
  }
  if (
    model === undefined &&
    title === undefined &&
    body.pinned === undefined &&
    workflow === undefined &&
    body.internetEnabled === undefined &&
    body.characterId === undefined
    && body.temperature === undefined
    && body.maxOutputTokens === undefined
  ) {
    return NextResponse.json({ error: "at least one session field is required" }, { status: 400 });
  }

  const { id } = await params;

  try {
    const result = await updateChatSession(id, LOCAL_USER_ID, {
      ...(model !== undefined ? { model } : {}),
      ...(title !== undefined ? { title } : {}),
      ...(typeof body.pinned === "boolean" ? { pinned: body.pinned } : {}),
      ...(workflow !== undefined ? { workflow } : {}),
      ...(typeof body.internetEnabled === "boolean"
        ? { internet_enabled: body.internetEnabled, update_internet: true }
        : {}),
      ...(body.characterId !== undefined
        ? {
            character_id: typeof body.characterId === "string" ? body.characterId : null,
            update_character: true,
          }
        : {}),
      ...(typeof body.temperature === "number" ? { temperature: body.temperature } : {}),
      ...(typeof body.maxOutputTokens === "number" ? { max_output_tokens: body.maxOutputTokens } : {}),
    });
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "chat backend unreachable, try again in a sec");
  }
}

export async function POST(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const body = (await request.json().catch(() => ({}))) as { message_index?: unknown };
  if (body.message_index !== undefined &&
      (typeof body.message_index !== "number" || !Number.isInteger(body.message_index) || body.message_index < 0)) {
    return NextResponse.json({ error: "message_index must be a non-negative integer" }, { status: 400 });
  }

  const { id } = await params;

  try {
    const result = await branchChatSession(
      id,
      LOCAL_USER_ID,
      typeof body.message_index === "number" ? body.message_index : undefined,
    );
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "chat backend unreachable, try again in a sec");
  }
}
