import { NextResponse } from "next/server";

import { searchWorkspace } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

interface RouteContext {
  params: Promise<{ workspaceId: string }>;
}

export async function GET(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const query = new URL(request.url).searchParams.get("q")?.trim() ?? "";
  if (query.length > 120) return NextResponse.json({ error: "search query is too long" }, { status: 400 });
  if (query.length < 2) return NextResponse.json({ results: [] });
  const { workspaceId } = await context.params;
  try {
    return NextResponse.json(await searchWorkspace(workspaceId, query));
  } catch (error) {
    return backendErrorResponse(error, "workspace backend unreachable, try again in a sec");
  }
}
