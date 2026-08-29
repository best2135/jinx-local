import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson, unavailable } from "../_utils";

export async function startMove(request: Request, path: "move" | "move/resume") {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ error: "Library path is invalid" }, { status: 400 });
  }
  if (!body || typeof body !== "object" || typeof (body as { target_root?: unknown }).target_root !== "string") {
    return NextResponse.json({ error: "Library path is invalid" }, { status: 400 });
  }
  try {
    const response = await fetch(`${FASTAPI_URL}/desktop/storage/${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Internal-Secret": API_SHARED_SECRET },
      body: JSON.stringify({ target_root: (body as { target_root: string }).target_root }),
      cache: "no-store",
    });
    return proxyJson(
      response,
      path === "move" ? "couldn't move the Jinx Library" : "couldn't resume the Jinx Library move",
    );
  } catch {
    return unavailable(path === "move" ? "couldn't move the Jinx Library" : "couldn't resume the Jinx Library move");
  }
}
