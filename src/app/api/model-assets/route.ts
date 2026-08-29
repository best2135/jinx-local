import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson } from "../desktop/model-catalog/_utils";

export const dynamic = "force-dynamic";

async function forward(request: Request, path: string, method: "GET" | "POST", fallback: string) {
  try {
    const response = await fetch(`${FASTAPI_URL}${path}`, {
      method,
      headers: {
        ...(method === "POST" ? { "Content-Type": "application/json" } : {}),
        "X-Internal-Secret": API_SHARED_SECRET,
      },
      ...(method === "POST" ? { body: await request.text() } : {}),
      cache: "no-store",
    });
    return proxyJson(response, fallback);
  } catch {
    return NextResponse.json({ error: fallback }, { status: 502 });
  }
}

export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const kind = new URL(request.url).searchParams.get("kind");
  const suffix = kind ? `?kind=${encodeURIComponent(kind)}` : "";
  return forward(request, `/desktop/model-assets${suffix}`, "GET", "couldn't load Model Library assets");
}

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  return forward(request, "/desktop/model-assets/import", "POST", "couldn't import that model folder");
}
