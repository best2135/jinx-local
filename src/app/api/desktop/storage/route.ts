import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson, unavailable } from "./_utils";

export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  try {
    const response = await fetch(`${FASTAPI_URL}/desktop/storage`, {
      headers: { "X-Internal-Secret": API_SHARED_SECRET },
      cache: "no-store",
    });
    return proxyJson(response, "couldn't read Library storage");
  } catch {
    return unavailable("couldn't read Library storage");
  }
}
