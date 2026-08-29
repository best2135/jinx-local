import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson } from "../../../desktop/model-catalog/_utils";

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  try {
    const response = await fetch(`${FASTAPI_URL}/desktop/model-assets/move/rollback`, {
      method: "POST",
      headers: { "X-Internal-Secret": API_SHARED_SECRET },
      cache: "no-store",
    });
    return proxyJson(response, "couldn't roll back that model move");
  } catch {
    return NextResponse.json({ error: "couldn't roll back that model move" }, { status: 502 });
  }
}
