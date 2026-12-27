import type { DatasetSlice, SliceCreator } from '../types';

/** The Datasets section: open recipe tabs (the recipes themselves live in the topology).
 *  It shares the right column with Tutorials and Exercises: opening one closes the others. */
export const createDatasetSlice: SliceCreator<DatasetSlice> = (set) => ({
  datasetsOpen: false,
  openRecipeIds: [],
  activeRecipeId: null,
  activeGroupId: null,
  previewGroupId: null,
  groupFocus: 0,

  setDatasetsOpen: (open) =>
    set((s) => {
      s.datasetsOpen = open;
      if (open) {
        s.tutorialsOpen = false;
        s.exercisesOpen = false;
      } else {
        s.activeGroupId = null;
        s.previewGroupId = null;
      }
    }, false, 'setDatasetsOpen'),

  openRecipe: (recipeId) =>
    set((s) => {
      if (!s.openRecipeIds.includes(recipeId)) s.openRecipeIds.push(recipeId);
      if (s.activeRecipeId !== recipeId) {
        s.activeGroupId = null;
        s.previewGroupId = null;
      }
      s.activeRecipeId = recipeId;
      s.datasetsOpen = true;
      s.tutorialsOpen = false;
      s.exercisesOpen = false;
    }, false, 'openRecipe'),

  closeRecipe: (recipeId) =>
    set((s) => {
      const at = s.openRecipeIds.indexOf(recipeId);
      if (at === -1) return;
      s.openRecipeIds.splice(at, 1);
      if (s.activeRecipeId === recipeId) {
        s.activeRecipeId = s.openRecipeIds[Math.max(0, at - 1)] ?? null;
        s.activeGroupId = null;
        s.previewGroupId = null;
      }
    }, false, 'closeRecipe'),

  setActiveRecipe: (activeRecipeId) => set({ activeRecipeId, activeGroupId: null, previewGroupId: null }, false, 'setActiveRecipe'),

  setActiveGroup: (activeGroupId) => set({ activeGroupId, previewGroupId: null }, false, 'setActiveGroup'),

  setPreviewGroup: (previewGroupId) => set({ previewGroupId }, false, 'setPreviewGroup'),

  focusGroup: (groupId) => set((s) => { s.activeGroupId = groupId; s.previewGroupId = null; s.groupFocus += 1; }, false, 'focusGroup'),

  resetDatasetSession: () => set({ openRecipeIds: [], activeRecipeId: null, activeGroupId: null, previewGroupId: null }, false, 'resetDatasetSession'),
});
