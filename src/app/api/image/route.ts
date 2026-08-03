import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { BackendError, generateImage } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const { prompt, model } = await request.json();
  if (typeof prompt !== "string" || !prompt.trim()) {
    return NextResponse.json({ error: "empty prompt" }, { status: 400 });
  }

  try {
    const result = await generateImage(
      prompt.trim(),
      typeof model === "string" ? model : "juggernaut",
      LOCAL_USER_ID,
    );
    return NextResponse.json(result);
  } catch (err) {
    if (err instanceof BackendError) {
      return NextResponse.json({ error: err.message }, { status: err.status });
    }
    return NextResponse.json({ error: "image backend unreachable, try again in a sec" }, { status: 502 });
  }
}
