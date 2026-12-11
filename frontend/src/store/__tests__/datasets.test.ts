import { beforeEach, describe, expect, it, vi } from 'vitest';
import { clearHistory, redo, setLockedEditHandler, undo, useAppStore } from '../index';
import type { TopologyData } from '@/types/topology';
import { defaultRecipe, newActivity, newRule } from '@/features/datasets/model';

const S = () => useAppStore.getState();
const recipes = () => (S().topology as TopologyData).datasets ?? [];

beforeEach(() => {
  S().setAgentLock(null);
  S().clearBackend();
  S().newTopology('Test');
  S().resetDatasetSession();
  S().setDatasetsOpen(false);
  S().setTutorialsOpen(false);
  clearHistory();
});

describe('dataset recipes (topology slice)', () => {
  it('adds and edits recipes, dirty and undoable one step per edit', () => {
    const id = S().addDatasetRecipe(defaultRecipe('Scenario B'));
    expect(recipes()[0]).toMatchObject({ id, name: 'Scenario B', capture: [], activity: [] });
    expect(S().dirty).toBe(true);
    S().editDatasetRecipe(id, (r) => { r.activity.push(newActivity('wait')); });
    S().editDatasetRecipe(id, (r) => { r.activity[0].seconds = 90; });
    expect(recipes()[0].activity[0].seconds).toBe(90);
    undo();
    expect(recipes()[0].activity[0].seconds).toBe(30);
    undo();
    expect(recipes()[0].activity).toEqual([]);
    redo();
    expect(recipes()[0].activity).toHaveLength(1);
  });

  it('duplicates with new ids throughout, right after the original', () => {
    const a = S().addDatasetRecipe(defaultRecipe('A'));
    const b = S().addDatasetRecipe(defaultRecipe('B'));
    S().editDatasetRecipe(a, (r) => {
      r.capture.push({ id: 'p1', target: { kind: 'node', node_id: 'h1' }, filter: '', headers_only: false });
      r.activity.push({ ...newActivity('command'), id: 'b1' });
      r.rules.push({ ...newRule('normal'), id: 'r1' });
    });
    const copy = S().duplicateDatasetRecipe(a)!;
    expect(recipes().map((r) => r.id)).toEqual([a, copy, b]);
    const c = recipes()[1];
    expect(c.name).toBe('A (copy)');
    expect(c.capture[0].id).not.toBe('p1');
    expect(c.activity[0].id).not.toBe('b1');
    expect(c.rules[0].id).not.toBe('r1');
    expect(c.capture[0].target).toEqual({ kind: 'node', node_id: 'h1' });
    S().removeDatasetRecipe(a);
    expect(recipes().map((r) => r.id)).toEqual([copy, b]);
  });

  it('is refused while an agent run edits the topology', () => {
    const id = S().addDatasetRecipe(defaultRecipe('A'));
    S().setBackendInfo({ id: 'topo-1', name: 'Lab', status: 'idle', version: 3 });
    S().setAgentLock({ topologyId: 'topo-1', chatId: 'chat-1', jobId: 'job-1' });
    const refused = vi.fn();
    setLockedEditHandler(refused);
    S().editDatasetRecipe(id, (r) => { r.name = 'changed'; });
    S().addDatasetRecipe(defaultRecipe('B'));
    expect(recipes().map((r) => r.name)).toEqual(['A']);
    expect(refused).toHaveBeenCalledTimes(2);
    setLockedEditHandler(null);
  });
});

describe('the Datasets section (session slice)', () => {
  it('opens recipes as tabs, and shares the right column with Tutorials', () => {
    S().setTutorialsOpen(true);
    S().openRecipe('r1');
    S().openRecipe('r2');
    expect(S()).toMatchObject({ datasetsOpen: true, tutorialsOpen: false, openRecipeIds: ['r1', 'r2'], activeRecipeId: 'r2' });
    S().closeRecipe('r2');
    expect(S().activeRecipeId).toBe('r1');
    S().openTutorial('t1');
    expect(S()).toMatchObject({ datasetsOpen: false, tutorialsOpen: true });
    S().resetDatasetSession();
    expect(S()).toMatchObject({ openRecipeIds: [], activeRecipeId: null });
  });

  it('opens a group, previews another under the pointer, and asks the canvas to show one', () => {
    S().openRecipe('r1');
    S().setPreviewGroup('g2');
    expect(S()).toMatchObject({ activeGroupId: null, previewGroupId: 'g2' });
    S().setActiveGroup('g1');
    expect(S()).toMatchObject({ activeGroupId: 'g1', previewGroupId: null });
    const before = S().groupFocus;
    S().focusGroup('g2');
    expect(S()).toMatchObject({ activeGroupId: 'g2', groupFocus: before + 1 });
    S().setPreviewGroup('g1');
    S().openRecipe('r2'); // another recipe: nothing open or previewed
    expect(S()).toMatchObject({ activeGroupId: null, previewGroupId: null });
  });
});
