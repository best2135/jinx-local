/**
 * Determinate progress bar for long-running background jobs (model
 * downloads). `progress` is 0-1, or null for an indeterminate state (shown
 * as a slim pulsing track) — e.g. before the first Content-Length-bearing
 * chunk arrives, or mid-way through an Ollama pull between status lines.
 */
export function ProgressBar({ progress, label = "Download progress" }: { progress: number | null; label?: string }) {
  const pct = progress === null ? null : Math.max(0, Math.min(1, progress)) * 100;
  const roundedPct = pct === null ? null : Math.round(pct);

  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuenow={roundedPct ?? undefined}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuetext={roundedPct === null ? "In progress" : `${roundedPct}% complete`}
      className="app-progress h-1.5 w-full overflow-hidden rounded-full bg-surface-subtle"
    >
      <div
        className={
          "h-full origin-left rounded-full bg-text-primary transition-transform duration-300 ease-out " +
          (pct === null ? "w-1/3 animate-pulse" : "")
        }
        style={pct === null ? undefined : { transform: `scaleX(${pct / 100})` }}
      />
    </div>
  );
}
