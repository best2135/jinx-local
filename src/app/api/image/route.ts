import { NextResponse } from "next/server";

import { LOCAL_USER_ID } from "@/lib/current-user";
import { generateImage, type LoraSelection } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { MOBILE_HIDDEN_MODEL_KEYS } from "@/lib/mobile-restrictions";
import { backendErrorResponse } from "@/lib/route-errors";

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  const { prompt, model, width, height, enhance, loras, negativePrompt, negative_prompt } = await request.json();
  if (typeof prompt !== "string" || !prompt.trim()) {
    return NextResponse.json({ error: "empty prompt" }, { status: 400 });
  }
  const resolvedNegative = typeof negativePrompt === "string" ? negativePrompt : typeof negative_prompt === "string" ? negative_prompt : undefined;
  if (
    loras !== undefined &&
    (!Array.isArray(loras) ||
      loras.length > 4 ||
      loras.some(
        (item) =>
          !item ||
          typeof item !== "object" ||
          typeof item.id !== "string" ||
          typeof item.strength !== "number" ||
          !Number.isFinite(item.strength) ||
          (item.region !== undefined &&
            !["global", "left", "right", "top", "bottom"].includes(item.region)),
      ))
  ) {
    return NextResponse.json({ error: "loras must contain up to four valid selections" }, { status: 400 });
  }


  // requireDeviceOrLocal already validated the token if present, so its
  // mere presence here means this request came from a paired mobile
  // device, not the web app (which never sends it).
  const isDeviceRequest = request.headers.get("x-device-token") !== null;
  if (isDeviceRequest && typeof model === "string" && MOBILE_HIDDEN_MODEL_KEYS.has(model)) {
    return NextResponse.json({ error: "model not available" }, { status: 403 });
  }

  try {
    const job = await generateImage(
      prompt.trim(),
      typeof model === "string" ? model : "juggernaut",
      LOCAL_USER_ID,
      typeof width === "number" ? width : undefined,
      typeof height === "number" ? height : undefined,
      typeof enhance === "boolean" ? enhance : true,
      Array.isArray(loras) ? (loras as LoraSelection[]) : [],
      resolvedNegative,
    );
    return NextResponse.json(job);

  } catch (err) {
    return backendErrorResponse(err, "image backend unreachable, try again in a sec");
  }
}
