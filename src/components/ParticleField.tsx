"use client";

import { useEffect, useRef } from "react";

interface Particle {
  baseX: number;
  baseY: number;
  x: number;
  y: number;
  vx: number;
  vy: number;
  size: number;
  phase: number;
}

const INTERACTION_RADIUS = 150;
const REPEL_STRENGTH = 2200;
const SPRING = 0.02;
const DAMPING = 0.9;

// Decorative, hero-only background: a field of points that drift, twinkle,
// and spring away from the pointer — the "draggable" effect referenced from
// Gemini's marketing page. Purely visual (aria-hidden), pointer-events-none
// so it never steals clicks from the CTA sitting above it, and it renders one
// static frame instead of animating when prefers-reduced-motion is set.
export function ParticleField({ className }: { className?: string }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvasEl = canvasRef.current;
    if (!canvasEl) return;
    const ctx = canvasEl.getContext("2d");
    if (!ctx) return;

    return setUpParticleField(canvasEl, ctx);
  }, []);

  return <canvas ref={canvasRef} aria-hidden className={className} />;
}

function setUpParticleField(canvas: HTMLCanvasElement, context: CanvasRenderingContext2D) {
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);

  let particles: Particle[] = [];
  let width = 0;
  let height = 0;
  let frame = 0;
  let raf = 0;
  const pointer = { x: -9999, y: -9999 };

  function makeParticles() {
    const density = Math.max(90, Math.min(420, Math.floor((width * height) / 9000)));
    particles = Array.from({ length: density }, () => {
      const baseX = Math.random() * width;
      const baseY = Math.random() * height;
      return {
        baseX,
        baseY,
        x: baseX,
        y: baseY,
        vx: 0,
        vy: 0,
        size: Math.random() * 1.3 + 0.4,
        phase: Math.random() * Math.PI * 2,
      };
    });
  }

  function resize() {
    const rect = canvas.getBoundingClientRect();
    width = rect.width;
    height = rect.height;
    // Assigning canvas.width/height (even to the same value) clears the
    // pixel buffer. Harmless in the animated path since the next rAF frame
    // redraws, but ResizeObserver also fires an async initial callback right
    // after observe() — without this, that callback would wipe the single
    // frame the reduced-motion path draws and never repaint it.
    canvas.width = width * dpr;
    canvas.height = height * dpr;
    context.setTransform(dpr, 0, 0, dpr, 0, 0);
    makeParticles();
    if (reduceMotion) drawFrame();
  }

  function drawFrame() {
    context.clearRect(0, 0, width, height);
    for (const p of particles) {
      const twinkle = reduceMotion ? 0.45 : 0.3 + Math.abs(Math.sin(frame * 0.02 + p.phase)) * 0.55;
      context.globalAlpha = twinkle;
      context.fillStyle = "#ffffff";
      context.beginPath();
      context.arc(p.x, p.y, p.size, 0, Math.PI * 2);
      context.fill();
    }
    context.globalAlpha = 1;
  }

  function onPointerMove(event: PointerEvent) {
    const rect = canvas.getBoundingClientRect();
    pointer.x = event.clientX - rect.left;
    pointer.y = event.clientY - rect.top;
  }

  function step() {
    frame += 1;
    for (const p of particles) {
      const dx = p.x - pointer.x;
      const dy = p.y - pointer.y;
      const dist = Math.sqrt(dx * dx + dy * dy) || 1;
      if (dist < INTERACTION_RADIUS) {
        const force = ((INTERACTION_RADIUS - dist) / INTERACTION_RADIUS) * REPEL_STRENGTH;
        p.vx += (dx / dist) * force * 0.0016;
        p.vy += (dy / dist) * force * 0.0016;
      }
      p.vx += (p.baseX - p.x) * SPRING;
      p.vy += (p.baseY - p.y) * SPRING;
      p.vx *= DAMPING;
      p.vy *= DAMPING;
      p.x += p.vx;
      p.y += p.vy;
    }
    drawFrame();
    raf = requestAnimationFrame(step);
  }

  resize();
  const resizeObserver = new ResizeObserver(resize);
  resizeObserver.observe(canvas);

  if (!reduceMotion) {
    raf = requestAnimationFrame(step);
    window.addEventListener("pointermove", onPointerMove);
  }

  return () => {
    cancelAnimationFrame(raf);
    window.removeEventListener("pointermove", onPointerMove);
    resizeObserver.disconnect();
  };
}
