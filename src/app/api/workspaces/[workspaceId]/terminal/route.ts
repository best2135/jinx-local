import { NextResponse } from "next/server";

import { startWorkspaceTerminal } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

interface RouteContext {
  params: Promise<{ workspaceId: string }>;
}

function websocketOrigin(request: Request) {
  const configured = process.env.JINX_WORKSPACE_WS_ORIGIN?.trim();
  if (configured) return configured.replace(/\/$/, "");
  const url = new URL(request.url);
  return `${url.protocol === "https:" ? "wss" : "ws"}://${url.hostname}:8000`;
}

export async function POST(request: Request, context: RouteContext) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { workspaceId } = await context.params;
  try {
    const terminal = await startWorkspaceTerminal(workspaceId);
    return NextResponse.json({
      ...terminal,
      websocket_url: `${websocketOrigin(request)}${terminal.websocket_path}?token=${encodeURIComponent(terminal.token)}`,
    });
  } catch (error) {
    return backendErrorResponse(error, "terminal backend unreachable, try again in a sec");
  }
}
