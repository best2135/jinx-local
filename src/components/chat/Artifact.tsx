import { Download } from "lucide-react";

import { Button } from "@/components/ui/button";

interface ArtifactProps {
  kind: "image" | "video";
  src: string;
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
export function Artifact({ kind, src, alt, model, time, prompt, generationId }: ArtifactProps) {
  const archiveHref = `/api/archive/${encodeURIComponent(generationId)}/file`;

  return (
    <figure className="max-w-[38rem] space-y-2">
      <div className="overflow-hidden rounded-xl border bg-muted">
        {kind === "image" ? (
          // eslint-disable-next-line @next/next/no-img-element -- archive files and local base64 results are already optimized assets
          <img src={src} alt={alt} loading="lazy" className="block max-h-[30rem] w-full object-contain" />
        ) : (
          <video src={src} aria-label={alt} controls playsInline className="block max-h-[30rem] w-full object-contain" />
        )}
      </div>
      <figcaption className="space-y-1">
        <div className="flex items-center justify-between gap-3">
          <p className="font-mono text-xs text-muted-foreground">
            {model} · {time}
          </p>
          <Button asChild variant="outline" size="sm">
            <a href={archiveHref} download={`jinx-${kind}-${model}-${generationId}.${kind === "image" ? "png" : "mp4"}`}>
              <Download className="size-3.5" />
              <span>download</span>
            </a>
          </Button>
        </div>
        <p className="text-xs leading-relaxed text-muted-foreground">{prompt}</p>
      </figcaption>
    </figure>
  );
}
