import type { FitViewOptions } from '@xyflow/react';

type CanvasBounds = { width: number; height: number; bottom: number };

/** Prefer room above the overlay, but do not squeeze a card into a sliver. */
export function classFocusPadding(canvas?: CanvasBounds, panelTop?: number): NonNullable<FitViewOptions['padding']> {
  if (!canvas || canvas.width <= 0 || canvas.height <= 0) return 0.15;
  const top = 64;
  const bottom = panelTop === undefined ? 32 : Math.max(32, canvas.bottom - panelTop + 16);
  // On cramped canvases, fit the full canvas instead. Overlap can still occur,
  // but the user can pan the card instead of being forced to minimum zoom.
  if (canvas.height - top - bottom < 160 || canvas.width - 64 < 160) return 0.15;
  return { top: `${top}px`, right: '32px', bottom: `${bottom}px`, left: '32px' };
}
