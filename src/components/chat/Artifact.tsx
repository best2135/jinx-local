import { Download } from "lucide-react";

import { Button } from "@/components/ui/button";

interface ArtifactProps {
  kind: "image";
  src: string;
  alt: string;
  model: string;
  time: string;
  prompt: string;
  generationId: string;
}

/**
 * Reusable generated-media presentation: preview, then a metadata line
 * (model · time), then actions — the shape every artifact kind (image now,
 * video later) should render into. `kind` is a union of one today so a
 * future video artifact can add a case without reshaping this component.
 */
export function Artifact({ src, alt, model, time, prompt, generationId }: ArtifactProps) {
  const archiveHref = `/api/archive/${encodeURIComponent(generationId)}/file`;

  return (
    <figure className="max-w-[38rem] space-y-2">
      <div className="overflow-hidden rounded-xl border bg-muted">
        {/* eslint-disable-next-line @next/next/no-img-element -- archive files and local base64 results are already optimized assets */}
        <img src={src} alt={alt} loading="lazy" className="block max-h-[30rem] w-full object-cover" />
      </div>
      <figcaption className="space-y-1">
        <div className="flex items-center justify-between gap-3">
          <p className="font-mono text-xs text-muted-foreground">
            {model} · {time}
          </p>
          <Button asChild variant="outline" size="sm">
            <a href={archiveHref} download={`jinx-image-${model}-${generationId}.png`}>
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
