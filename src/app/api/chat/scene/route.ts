import { NextResponse } from "next/server";

import { generateChatScene } from "@/lib/api";
import { LOCAL_USER_ID } from "@/lib/current-user";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const body = (await request.json().catch(() => ({}))) as Record<string, unknown>;
  if (typeof body.sessionId !== "string" || !body.sessionId) {
    return NextResponse.json({ error: "missing sessionId" }, { status: 400 });
  }
  if (
    body.imageModel !== undefined &&
    (typeof body.imageModel !== "string" || body.imageModel.length > 160)
  ) {
    return NextResponse.json({ error: "imageModel must be a short string" }, { status: 400 });
  }

  try {
    return NextResponse.json(
      await generateChatScene(
        LOCAL_USER_ID,
        body.sessionId,
        typeof body.imageModel === "string" ? body.imageModel.trim() || undefined : undefined,
      ),
    );
  } catch (error) {
    return backendErrorResponse(error, "the local image service is unavailable");
  }
}
