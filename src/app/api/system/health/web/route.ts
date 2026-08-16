import { NextResponse } from "next/server";

import { getSystemHealth } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

/**
 * The web app's own path to the same read-only GPU/VRAM/container data
 * /api/system/health exposes to mobile — deliberately a *separate* route
 * rather than relaxing that one's guard. /api/system/health has no legacy
 * no-token caller to stay compatible with, so it always demands a paired
 * device token (see device-auth.ts's requireDevice); this route is for the
 * browser widget, so it follows the same same-origin-or-device-token
 * pattern every other shared route (chat/image/video/archive) already uses.
 */
export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  try {
    const result = await getSystemHealth();
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "backend unreachable, try again in a sec");
  }
}
