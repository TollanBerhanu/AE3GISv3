import { useStore } from 'zustand';
import { useShallow } from 'zustand/react/shallow';
import { useAppStore } from './index';
import type { AppState } from './types';

/** Multiple store fields at once without re-rendering on unrelated changes. */
export function useAppShallow<T>(selector: (s: AppState) => T): T {
  return useAppStore(useShallow(selector));
}

export function useUndoState(): { canUndo: boolean; canRedo: boolean } {
  return useStore(
    useAppStore.temporal,
    useShallow((s) => ({ canUndo: s.pastStates.length > 0, canRedo: s.futureStates.length > 0 })),
  );
}
