"use client";

import { InstalledModelPicker } from "@/components/InstalledModelPicker";
import type { ModelInfo } from "@/lib/api";

interface ChatModelPickerProps {
  models: ModelInfo[];
  selectedKey: string;
  onSelectionChange: (key: string) => void;
  helperText: string;
  loadError: string | null;
  selectionError: string | null;
  loading?: boolean;
  updating?: boolean;
  compact?: boolean;
  disabled?: boolean;
}

export function ChatModelPicker(props: ChatModelPickerProps) {
  return <InstalledModelPicker kind="chat" menuPlacement="above" {...props} />;
}
