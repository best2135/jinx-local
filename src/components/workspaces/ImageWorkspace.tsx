"use client";

/**
 * Stable image-studio entry shared by the Next route and the future desktop
 * React entry. Navigation is injected through onAnimate so this workspace
 * does not depend on next/navigation.
 */
export { ImageWorkspace } from "@/app/image/ImageClient";
export type { ImageClientProps as ImageWorkspaceProps } from "@/app/image/ImageClient";
