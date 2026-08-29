import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson, unavailable } from "../_utils";

export const dynamic = "force-dynamic";

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Library path is invalid" }, { status: 400 });
  }
  if (!body || typeof body !== "object" || typeof (body as { path?: unknown }).path !== "string") {
    return NextResponse.json({ error: "Library path is invalid" }, { status: 400 });
  }
  try {
    const response = await fetch(`${FASTAPI_URL}/desktop/storage/validate`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Internal-Secret": API_SHARED_SECRET },
      body: JSON.stringify({ path: (body as { path: string }).path }),
      cache: "no-store",
    });
    return proxyJson(response, "couldn't validate that Library folder");
  } catch {
    return unavailable("couldn't validate that Library folder");
  }
}
