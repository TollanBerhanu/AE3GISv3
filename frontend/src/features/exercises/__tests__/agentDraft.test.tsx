import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import * as api from '@/api/client';
import type { ExerciseDetail, ExerciseInput } from '@/api/client';
import { buildContext } from '@/features/agent/actions';
import { useAgentStore } from '@/features/agent/agentStore';
import { ToolCard } from '@/features/agent/ToolCard';
import { handleUiAction } from '@/features/agent/uiActions';
import { useAppStore } from '@/store';
import { toast, TooltipProvider } from '@/ui';
import { takeAgentDraft, toldAgent } from '../actions';
import { ExerciseEditor } from '../ExerciseEditor';
import { draftDirty, newExercise } from '../model';

const S = () => useAppStore.getState();
// As the model writes one: without what it has no use for.
const drafted = (title = 'Close telnet') => ({ title, goals: [{ id: 'g1', title: 'Why?', kind: 'written' }] }) as unknown as Partial<ExerciseInput>;
const saved = { id: 'e1', topology_id: 't1', version: 4, title: 'As saved', instructions: '', goals: drafted().goals, setup: { steps: [], traffic: [] } } as unknown as ExerciseDetail;
const mine = (title = 'My own') => {
  const value = { ...newExercise(), title };
  S().setExerciseDraft({ id: null, version: 0, value, opened: newExercise() });
  return value;
};
const offered = (spy: ReturnType<typeof vi.spyOn>) => (spy.mock.calls.at(-1)![1] as { action: { label: string; onClick: () => void } }).action;

beforeEach(() => {
  S().setBackendInfo({ id: 't1', name: 'Lab', status: 'idle', version: 1 });
  S().setExerciseDraft(null);
  toldAgent(null);
  vi.spyOn(api, 'getExerciseDetail').mockResolvedValue(saved);
});
afterEach(() => { cleanup(); S().setExerciseDraft(null); S().setExercisesOpen(false); S().clearBackend(); useAgentStore.getState().setStatus(null); vi.restoreAllMocks(); });

describe('an exercise the agent drafted', () => {
  it('opens in the form, unsaved, and says so', async () => {
    handleUiAction({ type: 'draft_exercise', topology_id: 't1', exercise_id: null, exercise: drafted() }, { jobId: 'j', chatId: 'c' });
    await vi.waitFor(() => expect(S().exerciseDraft).not.toBeNull());
    const draft = S().exerciseDraft!;
    expect(draft).toMatchObject({ id: null, byAgent: true, value: { title: 'Close telnet', time_limit_min: null, goals: [{ id: 'g1', hint: '', solution: [] }] } });
    expect(draftDirty(draft)).toBe(true); // leaving asks
    expect(S().exercisesOpen).toBe(true);
    render(<TooltipProvider><ExerciseEditor /></TooltipProvider>);
    expect(screen.getByRole('status')).toHaveTextContent('Nothing is saved yet');
  });

  it('stays out of a topology that isn’t open', () => {
    handleUiAction({ type: 'draft_exercise', topology_id: 'other', exercise_id: null, exercise: drafted() }, { jobId: 'j', chatId: 'c' });
    expect(S().exerciseDraft).toBeNull();
  });

  it('as a new version of one starts from the version that is saved', async () => {
    await takeAgentDraft('t1', 'e1', drafted());
    expect(S().exerciseDraft).toMatchObject({ id: 'e1', version: 4, value: { title: 'Close telnet' }, opened: { title: 'As saved' } });
  });

  it('never takes the place of what was typed since the agent was asked, unasked', async () => {
    const info = vi.spyOn(toast, 'info');
    mine();
    await takeAgentDraft('t1', null, drafted());
    expect(S().exerciseDraft!.value.title).toBe('My own');
    expect(offered(info).label).toBe('Show the draft');
    offered(info).onClick();
    await vi.waitFor(() => expect(S().exerciseDraft!.value.title).toBe('Close telnet'));
  });

  it('replaces what it was asked about, and what was there can be had back', async () => {
    const info = vi.spyOn(toast, 'info');
    toldAgent(mine());
    await takeAgentDraft('t1', null, drafted());
    expect(S().exerciseDraft!.value.title).toBe('Close telnet');
    expect(offered(info).label).toBe('Put it back');
    offered(info).onClick();
    expect(S().exerciseDraft!.value.title).toBe('My own');
  });

  it('makes way for the agent’s next one without a word, unless it was worked on', async () => {
    const info = vi.spyOn(toast, 'info');
    await takeAgentDraft('t1', null, drafted('First'));
    await takeAgentDraft('t1', null, drafted('Second'));
    expect(S().exerciseDraft!.value.title).toBe('Second');
    expect(info).not.toHaveBeenCalled();
    S().editExerciseDraft((x) => { x.title = 'Second, by me'; });
    await takeAgentDraft('t1', null, drafted('Third'));
    expect(S().exerciseDraft!.value.title).toBe('Second, by me');
    expect(offered(info).label).toBe('Show the draft');
  });

  it('can be opened again from the chat', async () => {
    const card = (topology_id?: string) => (
      <ToolCard chatId="c" call={{ id: '1', name: 'draft_exercise', input: { topology_id, exercise: drafted() } }} result={{ text: 'ok', is_error: false }} canSend />
    );
    const { rerender } = render(card('other'));
    expect(screen.queryByRole('button', { name: 'Open in the form' })).toBeNull();
    rerender(card());
    fireEvent.click(screen.getByRole('button', { name: 'Open in the form' }));
    await vi.waitFor(() => expect(S().exerciseDraft?.value.title).toBe('Close telnet'));
  });
});

describe('what the agent hears of the form', () => {
  const full = () => useAgentStore.getState().setStatus({ enabled: true, provider: 'fake', model: 'm', mode: 'full', reason: null, mcp_path: '' } as api.AgentStatus);

  it('is what is in it while that isn’t saved, for its author only', () => {
    expect(buildContext('/t/t1').exercise).toBeUndefined();
    mine('Half done');
    expect(buildContext('/t/t1').exercise).toBeUndefined(); // no agent, or the tutor
    full();
    expect(buildContext('/t/t1').exercise).toMatchObject({ id: null, title: 'Half done', draft: { title: 'Half done' } });
    S().setExerciseDraft(null);
    expect(buildContext('/t/t1').exercise).toBeUndefined();
  });
});
