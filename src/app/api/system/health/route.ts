import { NextResponse } from "next/server";

import { BackendError, getSystemHealth } from "@/lib/api";
import { requireDevice } from "@/lib/device-auth";

/**
 * Read-only GPU/VRAM/temp + container status. Unlike the shared chat/image/
 * video/archive routes, this has no legacy no-token web caller, so it always
 * requires a valid paired-device token rather than falling back to
 * same-origin trust.
 */
export async function GET(request: Request) {
  const denied = await requireDevice(request);
  if (denied) return denied;

  try {
    const result = await getSystemHealth();
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "backend unreachable, try again in a sec" }, { status: 502 });
  }
}
