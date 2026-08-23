interface ChatHeaderProps {
  assistantName: string;
  backend: string | null;
}

export function ChatHeader({ assistantName, backend }: ChatHeaderProps) {
  const sourceLabel = backend?.split(":", 1)[0] || "local";

  return (
    <div className="flex min-w-0 items-center justify-between gap-4 px-4 py-1.5 sm:px-5">
      <div className="flex min-w-0 items-center">
        <h2 className="truncate font-display text-base font-semibold tracking-[-0.02em]">
          {assistantName}
          <span className="ml-1.5 font-mono text-xs font-normal text-muted-foreground">· {sourceLabel}</span>
        </h2>
      </div>
    </div>
  );
}
