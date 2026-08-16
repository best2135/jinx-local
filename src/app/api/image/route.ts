import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { generateImage } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const { prompt, model, width, height } = await request.json();
  if (typeof prompt !== "string" || !prompt.trim()) {
    return NextResponse.json({ error: "empty prompt" }, { status: 400 });
  }

  try {
    const result = await generateImage(
      prompt.trim(),
      typeof model === "string" ? model : "juggernaut",
      LOCAL_USER_ID,
      typeof width === "number" ? width : undefined,
      typeof height === "number" ? height : undefined,
    );
    return NextResponse.json(result);
  } catch (err) {
    return backendErrorResponse(err, "image backend unreachable, try again in a sec");
  }
}
