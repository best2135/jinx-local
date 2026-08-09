import { NextResponse } from "next/server";

import { listDevices } from "@/lib/api";
import { backendErrorResponse } from "@/lib/route-errors";

/** Web Settings page's "Paired Devices" list — trusted local traffic only. */
export async function GET() {
  try {
    const result = await listDevices();
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "backend unreachable, try again in a sec");
  }
}
