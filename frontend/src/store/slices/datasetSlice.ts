import type { DatasetSlice, SliceCreator } from '../types';

/** The Datasets section: open recipe tabs (the recipes themselves live in the topology).
 *  It shares the right column with Tutorials: opening one closes the other. */
export const createDatasetSlice: SliceCreator<DatasetSlice> = (set) => ({
  datasetsOpen: false,
  openRecipeIds: [],
  activeRecipeId: null,

  setDatasetsOpen: (open) =>
    set((s) => {
      s.datasetsOpen = open;
      if (open) s.tutorialsOpen = false;
    }, false, 'setDatasetsOpen'),

  openRecipe: (recipeId) =>
    set((s) => {
      if (!s.openRecipeIds.includes(recipeId)) s.openRecipeIds.push(recipeId);
      s.activeRecipeId = recipeId;
      s.datasetsOpen = true;
      s.tutorialsOpen = false;
    }, false, 'openRecipe'),

  closeRecipe: (recipeId) =>
    set((s) => {
      const at = s.openRecipeIds.indexOf(recipeId);
      if (at === -1) return;
      s.openRecipeIds.splice(at, 1);
      if (s.activeRecipeId === recipeId) s.activeRecipeId = s.openRecipeIds[Math.max(0, at - 1)] ?? null;
    }, false, 'closeRecipe'),

  setActiveRecipe: (activeRecipeId) => set({ activeRecipeId }, false, 'setActiveRecipe'),

  resetDatasetSession: () => set({ openRecipeIds: [], activeRecipeId: null }, false, 'resetDatasetSession'),
});
