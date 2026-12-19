import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { startVideoChainJob } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const { prompt, numClips, sourceImageBase64, model, enhance, negativePrompt, negative_prompt } = await request.json();
  if (typeof prompt !== "string" || !prompt.trim()) {
    return NextResponse.json({ error: "empty prompt" }, { status: 400 });
  }
  const resolvedNegative = typeof negativePrompt === "string" ? negativePrompt : typeof negative_prompt === "string" ? negative_prompt : undefined;

  try {
    const result = await startVideoChainJob(
      prompt.trim(),
      typeof numClips === "number" ? numClips : 4,
      LOCAL_USER_ID,
      typeof sourceImageBase64 === "string" ? sourceImageBase64 : undefined,
      typeof model === "string" ? model : undefined,
      typeof enhance === "boolean" ? enhance : true,
      resolvedNegative,
    );
    return NextResponse.json(result);

  } catch (err) {
    return backendErrorResponse(err, "video backend unreachable, try again in a sec");
  }
}
