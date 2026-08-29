"use client";

import { InstalledModelPicker } from "@/components/InstalledModelPicker";
import type { JinxModelInfo as ModelInfo } from "@/lib/jinx-client/types";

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
  onManage?: () => void;
}

export function ChatModelPicker(props: ChatModelPickerProps) {
  return <InstalledModelPicker kind="chat" menuPlacement="above" {...props} />;
}
