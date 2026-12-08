import { describe, expect, it } from 'vitest';
import { getViewportForBounds } from '@xyflow/react';
import { classFocusPadding } from '../src/utils/classFocusPadding';

const card = { x: 0, y: 0, width: 290, height: 600 };

describe('class focus padding', () => {
  it.each([600, 900, 2400])('keeps a %ipx card above the panel on a narrow canvas', height => {
    const card = { x: -180, y: 450, width: 290, height };
    const canvas = { width: 600, height: 700, bottom: 800 };
    const panelTop = 610;
    const padding = classFocusPadding(canvas, panelTop);
    const viewport = getViewportForBounds(card, canvas.width, canvas.height, 0.05, 1, padding);
    expect(viewport.y + (card.y + card.height) * viewport.zoom).toBeLessThanOrEqual(panelTop - 100 - 16);
    expect(viewport.y + card.y * viewport.zoom).toBeGreaterThanOrEqual(64);
  });

  it.each([
    { width: 600, height: 180, bottom: 280, panelTop: 140 },
    { width: 600, height: 700, bottom: 800, panelTop: 200 },
    { width: 180, height: 700, bottom: 800, panelTop: 610 },
  ])('fits the whole canvas when the overlay leaves too little room: %o', ({ panelTop, ...canvas }) => {
    const padding = classFocusPadding(canvas, panelTop);
    const viewport = getViewportForBounds(card, canvas.width, canvas.height, 0.05, 1, padding);
    expect(padding).toBe(0.15);
    expect(viewport.zoom).toBeGreaterThan(0.05);
    expect(viewport.y).toBeGreaterThanOrEqual(0);
    expect(viewport.y + card.height * viewport.zoom).toBeLessThanOrEqual(canvas.height);
  });

  it('handles missing and zero-sized canvas measurements', () => {
    expect(classFocusPadding()).toBe(0.15);
    expect(classFocusPadding({ width: 0, height: 0, bottom: 0 })).toBe(0.15);
  });
});
