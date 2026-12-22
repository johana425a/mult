// The ThinkingOrb component. One shared clock (performance.now) keeps
// every mounted orb in phase; each instance runs its own rAF loop but
// pauses automatically while offscreen (IntersectionObserver) or when
// the tab is hidden (visibilitychange). Reduced-motion users get a
// static representative frame that still follows the live theme.

import { useEffect, useRef } from 'react';
import type { MODE_DRAWS as ModeDraws } from './engine/registry';
import { resolvePreset } from './presets';
import { parseTint, useReducedMotion, useResolvedDark, useResolvedInk } from './theme';
import type { ThinkingOrbProps } from './types';

// DeepSteam local change: the painters are a lazy chunk (see index.ts). The
// canvas is decorative and stays blank for the moment before they arrive.
type Draws = typeof ModeDraws;
let loadedDraws: Draws | null = null;
let pendingDraws: Promise<Draws> | null = null;
function loadDraws(): Promise<Draws> {
  pendingDraws ??= import('./engine/registry').then((mod) => {
    loadedDraws = mod.MODE_DRAWS;
    return loadedDraws;
  }).catch((error: unknown) => {
    pendingDraws = null;
    throw error;
  });
  return pendingDraws;
}

const LABELS: Record<string, string> = {
  working: 'Working…',
  searching: 'Searching…',
  solving: 'Solving…',
  listening: 'Listening…',
  connecting: 'Connecting…',
  weaving: 'Weaving…',
  composing: 'Composing…',
  breathing: 'Thinking…',
  shaping: 'Shaping…'
};

interface PaintOptions {
  state: NonNullable<ThinkingOrbProps['state']>;
  size: NonNullable<ThinkingOrbProps['size']>;
  dark: boolean;
  ink: Parameters<typeof parseTint>[0];
  speed: number;
  paused: boolean;
  reduced: boolean;
  superSample: number;
}

function paint(
  canvas: HTMLCanvasElement,
  MODE_DRAWS: Draws,
  { state, size, dark, ink, speed, paused, reduced, superSample }: PaintOptions,
): (() => void) | undefined {
  const dpr =
    Math.min(2, (typeof devicePixelRatio !== 'undefined' && devicePixelRatio) || 1) *
    superSample;
  canvas.width = Math.round(size * dpr);
  canvas.height = Math.round(size * dpr);
  const ctx = canvas.getContext('2d');
  if (!ctx) return undefined;

  const { mode, speed: baseSpeed, opts } = resolvePreset(state, size);
  const draw = MODE_DRAWS[mode];
  const effSpeed = baseSpeed * speed;
  const tint = parseTint(ink);

  const frame = (tSec: number) => {
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, size, size);
    draw(ctx, size, tSec, dark, opts, tint);
  };

  // reduced motion → one static, deterministic frame
  if (reduced) {
    frame(0.6);
    return undefined;
  }

  let raf = 0;
  let running = false;
  const loop = () => {
    frame((performance.now() / 1000) * effSpeed);
    if (running) raf = requestAnimationFrame(loop);
  };
  const start = () => {
    if (running || paused) return;
    running = true;
    raf = requestAnimationFrame(loop);
  };
  const stop = () => {
    running = false;
    cancelAnimationFrame(raf);
  };

  // draw at least one frame even when paused/offscreen
  frame((performance.now() / 1000) * effSpeed);

  // pause offscreen + on hidden tabs — free when not visible
  let visible = true;
  const io =
    typeof IntersectionObserver !== 'undefined'
      ? new IntersectionObserver(([entry]) => {
          visible = entry.isIntersecting;
          if (visible && document.visibilityState !== 'hidden') start();
          else stop();
        })
      : null;
  io?.observe(canvas);
  const onVis = () => {
    if (document.visibilityState === 'hidden') stop();
    else if (visible) start();
  };
  document.addEventListener('visibilitychange', onVis);
  if (!io) start();

  return () => {
    stop();
    io?.disconnect();
    document.removeEventListener('visibilitychange', onVis);
  };
}

export function ThinkingOrb({
  state = 'working',
  size = 64,
  theme = 'auto',
  speed = 1,
  paused = false,
  superSample = 1,
  style,
  'aria-label': ariaLabel,
  ...rest
}: ThinkingOrbProps) {
  const ref = useRef<HTMLCanvasElement | null>(null);
  const dark = useResolvedDark(theme, ref);
  const ink = useResolvedInk(ref);
  const reduced = useReducedMotion();

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    const options: PaintOptions = { state, size, dark, ink, speed, paused, reduced, superSample };
    if (loadedDraws) return paint(canvas, loadedDraws, options);
    let cancelled = false;
    let cleanup: (() => void) | undefined;
    void loadDraws().then((draws) => {
      if (!cancelled) cleanup = paint(canvas, draws, options);
    }).catch(() => undefined);
    return () => {
      cancelled = true;
      cleanup?.();
    };
  }, [state, size, dark, ink, speed, paused, reduced, superSample]);

  return (
    <canvas
      ref={ref}
      role="img"
      aria-label={ariaLabel ?? LABELS[state]}
      style={{ width: size, height: size, display: 'block', ...style }}
      {...rest}
    />
  );
}
