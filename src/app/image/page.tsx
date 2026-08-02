import type { Metadata } from "next";

import { getImageModels } from "@/lib/api";

import { ImageClient } from "./ImageClient";

export const metadata: Metadata = {
  title: "Image generation — Jinx AI",
};

export default async function ImagePage() {
  const { models } = await getImageModels().catch(() => ({ models: [] }));

  return <ImageClient models={models} />;
}
