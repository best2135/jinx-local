import { NextResponse } from "next/server";

import { getVideoModels } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

/** Mobile-facing counterpart to the web app's server-component model fetch. */
export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  try {
    const result = await getVideoModels();
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "backend unreachable, try again in a sec");
  }
}
