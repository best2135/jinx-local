"use client";

import { useEffect, useRef } from "react";

interface OrbPoint {
  x: number;
  y: number;
  z: number;
}

const POINT_COUNT = 680;
const GOLDEN_ANGLE = Math.PI * (3 - Math.sqrt(5));

function createSpherePoints(): OrbPoint[] {
  return Array.from({ length: POINT_COUNT }, (_, index) => {
    const y = 1 - (index / (POINT_COUNT - 1)) * 2;
    const radius = Math.sqrt(1 - y * y);
    const theta = GOLDEN_ANGLE * index;
    return {
      x: Math.cos(theta) * radius,
      y,
      z: Math.sin(theta) * radius,
    };
  });
}

const SPHERE_POINTS = createSpherePoints();

export function GenerativeOrb() {
  const canvasRef = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const context = canvas.getContext("2d");
    if (!context) return;

    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    let width = 0;
    let height = 0;
    let animationFrame = 0;
    let pointerX = 0;
    let pointerY = 0;

    const draw = (time: number) => {
      context.clearRect(0, 0, width, height);
      const size = Math.min(width, height);
      const sphereRadius = size * 0.39;
      const centerX = width * 0.51;
      const centerY = height * 0.5;
      const rotationY = time * 0.00012 + pointerX;
      const rotationX = -0.24 + pointerY;
      const cosY = Math.cos(rotationY);
      const sinY = Math.sin(rotationY);
      const cosX = Math.cos(rotationX);
      const sinX = Math.sin(rotationX);

      context.strokeStyle = "rgba(23, 22, 19, 0.07)";
      context.lineWidth = 1;
      for (const scale of [0.58, 0.78, 1]) {
        context.beginPath();
        context.ellipse(centerX, centerY, sphereRadius * scale, sphereRadius * scale * 0.3, -0.2, 0, Math.PI * 2);
        context.stroke();
      }

      for (const point of SPHERE_POINTS) {
        const rotatedX = point.x * cosY - point.z * sinY;
        const rotatedZ = point.x * sinY + point.z * cosY;
        const rotatedY = point.y * cosX - rotatedZ * sinX;
        const depth = point.y * sinX + rotatedZ * cosX;
        const perspective = 1 + depth * 0.13;
        const x = centerX + rotatedX * sphereRadius * perspective;
        const y = centerY + rotatedY * sphereRadius * perspective;
        const alpha = 0.09 + ((depth + 1) / 2) * 0.52;
        const pointSize = 0.65 + ((depth + 1) / 2) * 1.35;

        context.fillStyle = `rgba(23, 22, 19, ${alpha})`;
        context.fillRect(x, y, pointSize, pointSize);
      }

      if (!reducedMotion) animationFrame = requestAnimationFrame(draw);
    };

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      width = rect.width;
      height = rect.height;
      canvas.width = Math.max(1, Math.floor(width * dpr));
      canvas.height = Math.max(1, Math.floor(height * dpr));
      context.setTransform(dpr, 0, 0, dpr, 0, 0);
      if (reducedMotion) draw(0);
    };

    const onPointerMove = (event: PointerEvent) => {
      pointerX = (event.clientX / window.innerWidth - 0.5) * 0.28;
      pointerY = (event.clientY / window.innerHeight - 0.5) * 0.18;
    };

    const resizeObserver = new ResizeObserver(resize);
    resizeObserver.observe(canvas);
    window.addEventListener("pointermove", onPointerMove, { passive: true });
    resize();
    if (!reducedMotion) animationFrame = requestAnimationFrame(draw);

    return () => {
      cancelAnimationFrame(animationFrame);
      resizeObserver.disconnect();
      window.removeEventListener("pointermove", onPointerMove);
    };
  }, []);

  return <canvas ref={canvasRef} aria-hidden className="h-full w-full" />;
}
