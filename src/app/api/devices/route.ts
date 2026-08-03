import { NextResponse } from "next/server";

import { BackendError, listDevices } from "@/lib/api";

/** Web Settings page's "Paired Devices" list — trusted local traffic only. */
export async function GET() {
  try {
    const result = await listDevices();
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "backend unreachable, try again in a sec" }, { status: 502 });
  }
}
