import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson } from "../_utils";

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "catalog download request is invalid" }, { status: 400 });
  }
  if (!body || typeof body !== "object" || typeof (body as { key?: unknown }).key !== "string") {
    return NextResponse.json({ error: "catalog download request is invalid" }, { status: 400 });
  }
  const key = (body as { key: string }).key.trim();
  if (!key) return NextResponse.json({ error: "empty catalog entry key" }, { status: 400 });

  try {
    const response = await fetch(`${FASTAPI_URL}/desktop/model-catalog/download`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Internal-Secret": API_SHARED_SECRET },
      body: JSON.stringify({ key }),
      cache: "no-store",
    });
    return proxyJson(response, "couldn't start the catalog download");
  } catch {
    return NextResponse.json({ error: "couldn't start the catalog download" }, { status: 502 });
  }
}
