import { Progress } from "@/components/ui/progress";

/**
 * Determinate progress bar for long-running background jobs (model
 * downloads). `progress` is 0-1, or null for an indeterminate state (shown
 * as a slim pulsing track) — e.g. before the first Content-Length-bearing
 * chunk arrives, or mid-way through an Ollama pull between status lines.
 */
export function ProgressBar({ progress, label = "Download progress" }: { progress: number | null; label?: string }) {
  const pct = progress === null ? null : Math.max(0, Math.min(1, progress)) * 100;
  const roundedPct = pct === null ? null : Math.round(pct);

  if (pct === null) {
    return (
      <div
        role="progressbar"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuetext="In progress"
        className="h-1 w-full overflow-hidden rounded-full bg-muted"
      >
        <div className="h-full w-1/3 origin-left animate-pulse rounded-full bg-primary" />
      </div>
    );
  }

  return (
    <Progress
      value={pct}
      aria-label={label}
      aria-valuetext={`${roundedPct}% complete`}
      className="h-1"
    />
  );
}
