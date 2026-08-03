import type { Metadata } from "next";

import { getVideoModels } from "@/lib/api";

import { VideoClient } from "./VideoClient";

export const metadata: Metadata = {
  title: "Video generation - Jinx AI",
};

export default async function VideoPage() {
  const { models } = await getVideoModels().catch(() => ({ models: [] }));

  return <VideoClient models={models} />;
}
