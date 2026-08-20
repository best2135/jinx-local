export type ChatWorkflowId = "general" | "coding" | "roleplay" | "education";

export interface ChatWorkflowPreset {
  id: Exclude<ChatWorkflowId, "general">;
  label: string;
  description: string;
}

/** The three intentional entry points shown when a conversation is empty. */
export const CHAT_WORKFLOW_PRESETS: ChatWorkflowPreset[] = [
  { id: "coding", label: "Coding", description: "Build, debug, and explain software." },
  { id: "roleplay", label: "Roleplay", description: "Stay in character and follow the scene." },
  { id: "education", label: "Education", description: "Learn through clear explanations and practice." },
];

export const CHAT_WORKFLOW_IDS: ChatWorkflowId[] = ["general", "coding", "roleplay", "education"];

export function isChatWorkflowId(value: unknown): value is ChatWorkflowId {
  return typeof value === "string" && CHAT_WORKFLOW_IDS.includes(value as ChatWorkflowId);
}
