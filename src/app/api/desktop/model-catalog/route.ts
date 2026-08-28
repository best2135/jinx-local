import { NextResponse } from "next/server";

import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson } from "./_utils";

export const dynamic = "force-dynamic";

async function readCatalog(path: string, init?: RequestInit, fallback = "signed model catalog unavailable") {
  try {
    const response = await fetch(`${FASTAPI_URL}${path}`, {
      ...init,
      headers: { ...(init?.headers ?? {}), "X-Internal-Secret": API_SHARED_SECRET },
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
  return readCatalog("/desktop/model-catalog");
}

export async function POST(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  return readCatalog(
    "/desktop/model-catalog/refresh",
    { method: "POST" },
    "couldn't refresh the signed model catalog",
  );
}
