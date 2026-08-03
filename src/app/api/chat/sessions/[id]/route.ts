import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { BackendError, deleteChatSession, getSessionMessages } from "@/lib/api";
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
