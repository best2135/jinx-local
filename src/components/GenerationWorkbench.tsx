import type { ReactNode } from "react";

type GenerationWorkbenchProps = {
  controlsTitle: string;
  controlsId: string;
  controls: ReactNode;
  stageTitle: string;
  stageId: string;
  stageStatus?: ReactNode;
  announcement: string;
  busy: boolean;
  children: ReactNode;
};

export function GenerationWorkbench({
  controlsTitle,
  controlsId,
  controls,
  stageTitle,
  stageId,
  stageStatus,
  announcement,
  busy,
  children,
}: GenerationWorkbenchProps) {
  return (
    <div className="generation-workbench" aria-busy={busy}>
      <section className="generation-workbench__controls" aria-labelledby={controlsId}>
        <header className="generation-workbench__header">
          <div>
            <p className="mono-label">Local generation</p>
            <h1 id={controlsId} className="section-title mt-1">{controlsTitle}</h1>
          </div>
          <span className="app-runtime-tag"><span aria-hidden className="app-runtime-dot" /> Local</span>
        </header>
        {controls}
      </section>

      <section className="generation-workbench__stage" aria-labelledby={stageId}>
        <header className="generation-workbench__header">
          <h2 id={stageId} className="font-display text-[15px] font-semibold">{stageTitle}</h2>
          {stageStatus}
        </header>
        <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">{announcement}</p>
        <div className="generation-workbench__media">{children}</div>
      </section>
    </div>
  );
}

export function MediaStageIcon({ kind }: { kind: "image" | "video" }) {
  return (
    <span className="grid h-11 w-11 place-items-center rounded-lg border border-border-default bg-surface-subtle text-text-secondary">
      <svg aria-hidden width="24" height="24" viewBox="0 0 24 24" fill="none">
        <rect x="3.5" y="4.5" width="17" height="15" rx="3" stroke="currentColor" strokeWidth="1.4" />
        {kind === "image" ? (
          <>
            <circle cx="9" cy="10" r="1.6" stroke="currentColor" strokeWidth="1.4" />
            <path d="m5 17 4.5-4.5a2 2 0 0 1 2.6-.1L14 14l2-2a2 2 0 0 1 2.7.1L20.5 14" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" strokeLinecap="round" />
          </>
        ) : (
          <path d="m9.5 9 6 3-6 3z" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
        )}
      </svg>
    </span>
  );
}
