import { NextResponse } from "next/server";

import { BackendError, getChatModels } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";

/** Installed Ollama models plus the saved default, for web and paired devices. */
export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  try {
    const result = await getChatModels();
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "backend unreachable, try again in a sec" }, { status: 502 });
  }
}
