import { requireDeviceOrLocal } from "@/lib/device-auth";

import { proxyJobRequest } from "../../_utils";

export async function POST(request: Request, { params }: { params: Promise<{ jobId: string }> }) {
  const denied = await requireDeviceOrLocal(request);
  if (denied) return denied;
  const { jobId } = await params;
  return proxyJobRequest(
    `/jobs/${encodeURIComponent(jobId)}/resume?user_id=local`,
    { method: "POST" },
    "couldn't resume that download",
  );
}
