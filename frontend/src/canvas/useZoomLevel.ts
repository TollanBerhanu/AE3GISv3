import { useStore } from '@xyflow/react';

export type ZoomLevel = 'full' | 'compact' | 'minimal';

/** Semantic zoom buckets so nodes can drop detail when zoomed out. */
export function useZoomLevel(): ZoomLevel {
  return useStore((s) => {
    const z = s.transform[2];
    if (z < 0.4) return 'minimal';
    if (z < 0.7) return 'compact';
    return 'full';
  });
}

/** How much larger a link's label is drawn, so it can be read on a map zoomed
 *  out to show a whole site. In steps: a zoom gesture moves it a few times only. */
export function useLabelScale(): number {
  return useStore((s) => labelScale(s.transform[2]));
}

export function labelScale(zoom: number): number {
  return Math.min(2.5, Math.max(1, Math.round((0.85 / zoom) * 4) / 4));
}
