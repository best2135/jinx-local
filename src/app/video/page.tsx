import type { Metadata } from "next";
import { connection } from "next/server";

import { getVideoModels } from "@/lib/api";

import { VideoClient } from "./VideoClient";

export const metadata: Metadata = {
  title: "Video generation - Jinx AI",
};

export default async function VideoPage() {
  await connection();

  const modelResult = await getVideoModels()
    .then(({ models }) => ({ models, modelLoadError: null }))
    .catch(() => ({
      models: [],
      modelLoadError: "The local video model service could not be reached. Check the API service, then reload.",
    }));

  return (
    <div className="app-page app-route--video mx-auto flex w-full max-w-[1400px] flex-col gap-6 px-4 py-7 sm:px-7 sm:py-8">
      <VideoClient models={modelResult.models} modelLoadError={modelResult.modelLoadError} />
    </div>
  );
}
