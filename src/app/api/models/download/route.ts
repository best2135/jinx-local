import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { startModelDownload, type ModelKind } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

const VALID_KINDS: ModelKind[] = ["image", "video", "chat"];

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const { kind, key } = await request.json();
  if (typeof kind !== "string" || !VALID_KINDS.includes(kind as ModelKind)) {
    return NextResponse.json({ error: "unknown model kind" }, { status: 400 });
  }
  if (typeof key !== "string" || !key.trim()) {
    return NextResponse.json({ error: "empty model key" }, { status: 400 });
  }

  try {
    const result = await startModelDownload(kind as ModelKind, key.trim(), LOCAL_USER_ID);
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "backend unreachable, try again in a sec");
  }
}
