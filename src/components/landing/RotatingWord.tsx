"use client";

import { useEffect, useState } from "react";

const WORDS = ["think", "create", "code", "ship"] as const;

export function RotatingWord() {
  const [index, setIndex] = useState(0);

  useEffect(() => {
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (reducedMotion.matches) return;

    const timer = window.setInterval(() => {
      setIndex((current) => (current + 1) % WORDS.length);
    }, 2400);

    return () => window.clearInterval(timer);
  }, []);

  return (
    <span key={WORDS[index]} className="landing-word-enter relative inline-flex">
      {WORDS[index].split("").map((character, characterIndex) => (
        <span
          key={`${character}-${characterIndex}`}
          className="inline-block"
          style={{ animationDelay: `${characterIndex * 45}ms` }}
        >
          {character}
        </span>
      ))}
      <span aria-hidden className="absolute -bottom-1 left-0 h-2 w-full bg-black/8 sm:h-3" />
    </span>
  );
}
