export type ChatWorkflowId = "general" | "coding" | "roleplay" | "education";

export const CHAT_WORKFLOW_IDS: ChatWorkflowId[] = ["general", "coding", "roleplay", "education"];

export function isChatWorkflowId(value: unknown): value is ChatWorkflowId {
  return typeof value === "string" && CHAT_WORKFLOW_IDS.includes(value as ChatWorkflowId);
}
