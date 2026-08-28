"use client";

/**
 * Stable workspace entry for the browser route and the future desktop React
 * entry.  The route keeps its historical ChatClient name, while consumers
 * outside Next import the product surface from this directory.
 */
export { ChatWorkspace } from "@/app/chat/ChatClient";
export type { ChatClientProps as ChatWorkspaceProps } from "@/app/chat/ChatClient";
