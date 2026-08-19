import { Sparkles } from "lucide-react";

import { Logomark } from "@/components/Logomark";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

interface ChatHeaderProps {
  assistantName: string;
  backend: string | null;
  contextOpen: boolean;
  contextCount: number;
  onOpenContext: () => void;
}

export function ChatHeader({ assistantName, backend, contextOpen, contextCount, onOpenContext }: ChatHeaderProps) {
  return (
    <div className="flex min-w-0 items-center justify-between gap-4 border-b px-4 py-2.5 sm:px-5">
      <div className="flex min-w-0 items-center gap-2.5">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg border bg-muted text-foreground">
          <Logomark size={16} />
        </span>
        <h2 className="truncate font-display text-base font-semibold tracking-[-0.02em]">
          {assistantName}
          <span className="ml-1.5 font-mono text-xs font-normal text-muted-foreground">· {backend || "local"}</span>
        </h2>
      </div>
      <Button
        type="button"
        variant="outline"
        size="sm"
        aria-expanded={contextOpen}
        aria-controls="character-context-panel"
        onClick={onOpenContext}
        className="shrink-0 gap-1.5"
      >
        <Sparkles className="size-3.5" />
        <span>context</span>
        {contextCount > 0 && <Badge className="h-4 min-w-4 justify-center px-1 text-[10px]">{contextCount}</Badge>}
      </Button>
    </div>
  );
}
