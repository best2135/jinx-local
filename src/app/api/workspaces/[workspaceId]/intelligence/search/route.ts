import { NextResponse } from "next/server";

import { searchWorkspaceIndex } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

interface RouteContext {
  params: Promise<{ workspaceId: string }>;
}

const MODES = new Set(["all", "symbols", "references"] as const);

export async function GET(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const query = new URL(request.url).searchParams.get("q")?.trim() ?? "";
  const rawMode = new URL(request.url).searchParams.get("mode") ?? "all";
  if (query.length > 120 || query.length < 2 || !MODES.has(rawMode as "all" | "symbols" | "references")) {
    return NextResponse.json({ error: "query must be 2–120 characters and mode must be valid" }, { status: 400 });
  }
  const { workspaceId } = await context.params;
  try {
    return NextResponse.json(await searchWorkspaceIndex(workspaceId, query, rawMode as "all" | "symbols" | "references"));
  } catch (error) {
    return backendErrorResponse(error, "workspace index unavailable, try again in a sec");
  }
}
