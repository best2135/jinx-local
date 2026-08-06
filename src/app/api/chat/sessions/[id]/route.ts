import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import {
  BackendError,
  branchChatSession,
  deleteChatSession,
  getSessionMessages,
  updateChatSessionModel,
} from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";

export async function GET(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const { id } = await params;

  try {
    const result = await getSessionMessages(id, LOCAL_USER_ID);
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "chat backend unreachable, try again in a sec" }, { status: 502 });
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
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "chat backend unreachable, try again in a sec" }, { status: 502 });
  }
}

export async function PATCH(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const body = (await request.json().catch(() => ({}))) as { model?: unknown };
  const model = typeof body.model === "string" ? body.model.trim() : "";
  if (!model) {
    return NextResponse.json({ error: "model is required" }, { status: 400 });
  }

  const { id } = await params;

  try {
    const result = await updateChatSessionModel(id, LOCAL_USER_ID, model);
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "chat backend unreachable, try again in a sec" }, { status: 502 });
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
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "chat backend unreachable, try again in a sec" }, { status: 502 });
  }
}
