import { NextResponse } from "next/server";

import { BackendError, getVideoModels } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";

/** Mobile-facing counterpart to the web app's server-component model fetch. */
export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  try {
    const result = await getVideoModels();
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "backend unreachable, try again in a sec" }, { status: 502 });
  }
}
