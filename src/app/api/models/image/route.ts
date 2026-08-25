import { NextResponse } from "next/server";

import { getImageModels } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { MOBILE_HIDDEN_MODEL_KEYS } from "@/lib/mobile-restrictions";
import { backendErrorResponse } from "@/lib/route-errors";

/**
 * The web app fetches image models directly from a server component
 * (see src/app/image/page.tsx) — this route exists purely so mobile, which
 * has no server component to piggyback on, has an HTTP endpoint to hit.
 *
 * MOBILE_HIDDEN_MODEL_KEYS can hide selected models from the phone picker
 * without changing web visibility. The set is currently empty, so every
 * image model — including wai_nsfw_illustrious — is exposed to paired phones.
 * Enforcement against a client requesting a hidden key directly lives in
 * /api/image.
 */
export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  try {
    const result = await getImageModels();
    return NextResponse.json({
      ...result,
      models: result.models.filter((model) => !MOBILE_HIDDEN_MODEL_KEYS.has(model.key)),
    });
  } catch (err) {
    return backendErrorResponse(err, "backend unreachable, try again in a sec");
  }
}
