import { NextResponse } from "next/server";

import { BackendError, startModelDownload, type ModelKind } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";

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
    const result = await startModelDownload(kind as ModelKind, key.trim());
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "backend unreachable, try again in a sec" }, { status: 502 });
  }
}
