import { NextResponse } from "next/server";

import { getImageModels } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

/**
 * The web app fetches image models directly from a server component
 * (see src/app/image/page.tsx) — this route exists purely so mobile, which
 * has no server component to piggyback on, has an HTTP endpoint to hit.
 */
export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  try {
    const result = await getImageModels();
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "backend unreachable, try again in a sec");
  }
}
