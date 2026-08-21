import { Logomark } from "@/components/Logomark";

interface ChatHeaderProps {
  assistantName: string;
  backend: string | null;
}

export function ChatHeader({ assistantName, backend }: ChatHeaderProps) {
  const sourceLabel = backend?.split(":", 1)[0] || "local";

  return (
    <div className="flex min-w-0 items-center justify-between gap-4 px-4 py-1.5 sm:px-5">
      <div className="flex min-w-0 items-center gap-2.5">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg border bg-muted text-foreground">
          <Logomark size={16} />
        </span>
        <h2 className="truncate font-display text-base font-semibold tracking-[-0.02em]">
          {assistantName}
          <span className="ml-1.5 font-mono text-xs font-normal text-muted-foreground">· {sourceLabel}</span>
        </h2>
      </div>
    </div>
  );
}
