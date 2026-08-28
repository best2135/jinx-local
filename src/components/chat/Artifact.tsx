import { Download } from "lucide-react";

import { Button } from "@/components/ui/button";

interface ArtifactProps {
  kind: "image" | "video";
  src?: string | null;
  downloadHref?: string | null;
  alt: string;
  model: string;
  time: string;
  prompt: string;
  generationId: string;
}

/**
 * Reusable generated-media presentation: preview, then a metadata line
 * (model · time), then actions — shared by image and video results.
 */
export function Artifact({ kind, src, downloadHref, alt, model, time, prompt, generationId }: ArtifactProps) {
  const mediaHref = src ?? null;
  const saveHref = downloadHref ?? mediaHref;

  return (
    <figure className="max-w-[38rem] space-y-2">
      <div className="overflow-hidden rounded-xl border bg-muted">
        {mediaHref ? (
          kind === "image" ? (
            // eslint-disable-next-line @next/next/no-img-element -- generated media is a client-owned object URL
            <img src={mediaHref} alt={alt} loading="lazy" className="block max-h-[30rem] w-full object-contain" />
          ) : (
            <video src={mediaHref} aria-label={alt} controls playsInline className="block max-h-[30rem] w-full object-contain" />
          )
        ) : (
          <div className="flex min-h-32 items-center justify-center text-sm text-muted-foreground">
            Loading local media…
          </div>
        )}
      </div>
      <figcaption className="space-y-1">
        <div className="flex items-center justify-between gap-3">
          <p className="font-mono text-xs text-muted-foreground">
            {model} · {time}
          </p>
          {saveHref ? (
            <Button asChild variant="outline" size="sm">
              <a href={saveHref} download={`jinx-${kind}-${model}-${generationId}.${kind === "image" ? "png" : "mp4"}`}>
                <Download className="size-3.5" />
                <span>download</span>
              </a>
            </Button>
          ) : (
            <Button variant="outline" size="sm" disabled>
              <Download className="size-3.5" />
              <span>download</span>
            </Button>
          )}
        </div>
        <p className="text-xs leading-relaxed text-muted-foreground">{prompt}</p>
      </figcaption>
    </figure>
  );
}
