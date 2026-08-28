"use client";

import { useRouter } from "next/navigation";

import { ImageWorkspace, type ImageWorkspaceProps } from "@/components/workspaces/ImageWorkspace";

export function ImageRouteClient(props: ImageWorkspaceProps) {
  const router = useRouter();
  return <ImageWorkspace {...props} onAnimate={() => router.push("/video")} />;
}
