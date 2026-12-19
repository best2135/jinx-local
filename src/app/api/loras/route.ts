import { NextResponse } from "next/server";

import { getImageLoras, updateImageLora, type ImageLoraInfo } from "@/lib/api";
import { requireDeviceOrLocal } from "@/lib/device-auth";
import { backendErrorResponse } from "@/lib/route-errors";

export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  try {
    return NextResponse.json(await getImageLoras());
  } catch (error) {
    return backendErrorResponse(error, "LoRA library is unavailable");
  }
}

export async function PATCH(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  // Metadata management stays web-only; paired phones may list/select
  // installed LoRAs but cannot reclassify the host's local files.
  if (request.headers.get("x-device-token")) {
    return NextResponse.json({ error: "LoRA management is available on the PC only" }, { status: 403 });
  }
  const body = (await request.json().catch(() => null)) as
    | ({ id?: unknown } & Partial<ImageLoraInfo>)
    | null;
  if (
    !body ||
    typeof body.id !== "string" ||
    typeof body.label !== "string" ||
    typeof body.family !== "string" ||
    !Array.isArray(body.trigger_words) ||
    typeof body.default_strength !== "number"
  ) {
    return NextResponse.json({ error: "invalid LoRA metadata" }, { status: 400 });
  }
  try {
    return NextResponse.json(
      await updateImageLora(body.id, {
        label: body.label,
        family: body.family,
        trigger_words: body.trigger_words.filter((value): value is string => typeof value === "string"),
        default_strength: body.default_strength,
      }),
    );
  } catch (error) {
    return backendErrorResponse(error, "couldn’t update LoRA metadata");
  }
}
