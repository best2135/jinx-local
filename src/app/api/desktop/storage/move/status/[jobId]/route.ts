import { requireDeviceOrLocal } from "@/lib/device-auth";

import { API_SHARED_SECRET, FASTAPI_URL, proxyJson, unavailable } from "../../../_utils";

export const dynamic = "force-dynamic";

export async function GET(request: Request, { params }: { params: Promise<{ jobId: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { jobId } = await params;
  try {
    const response = await fetch(`${FASTAPI_URL}/desktop/storage/move/status/${encodeURIComponent(jobId)}`, {
      headers: { "X-Internal-Secret": API_SHARED_SECRET },
      cache: "no-store",
    });
    return proxyJson(response, "couldn't check the Jinx Library move");
  } catch {
    return unavailable("couldn't check the Jinx Library move");
  }
}
