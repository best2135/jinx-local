/**
 * Determinate progress bar for long-running background jobs (model
 * downloads). `progress` is 0-1, or null for an indeterminate state (shown
 * as a slim pulsing track) — e.g. before the first Content-Length-bearing
 * chunk arrives, or mid-way through an Ollama pull between status lines.
 */
export function ProgressBar({ progress }: { progress: number | null }) {
  const pct = progress === null ? null : Math.max(0, Math.min(1, progress)) * 100;

  return (
    <div
      role="progressbar"
      aria-valuenow={pct === null ? undefined : Math.round(pct)}
      aria-valuemin={0}
      aria-valuemax={100}
      className="h-1.5 w-full overflow-hidden rounded-full bg-paper-2"
    >
      <div
        className={
          "h-full rounded-full bg-ink transition-[width] duration-300 ease-out " +
          (pct === null ? "w-1/3 animate-pulse" : "")
        }
        style={pct === null ? undefined : { width: `${pct}%` }}
      />
    </div>
  );
}
