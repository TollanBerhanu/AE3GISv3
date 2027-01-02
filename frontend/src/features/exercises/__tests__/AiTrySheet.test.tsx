import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import * as api from '@/api/client';
import type { AiTry, ExerciseView } from '@/api/client';
import { useAppStore } from '@/store';
import { toast, TooltipProvider } from '@/ui';
import { AiTrySheet } from '../AiTrySheet';
import { closeAiTry, openAiTry, startAiTry, useAiTry } from '../aiTry';

const view = { id: 'e1', title: 'Close telnet' } as ExerciseView;
const step = (over: Partial<AiTry['steps'][number]>): AiTry['steps'][number] => ({ at: '2027-01-01T10:00:00Z', kind: 'say', text: '', where: '', output: '', ok: null, ...over });
const goal = (over: Partial<AiTry['goals'][number]>): AiTry['goals'][number] => ({ id: 'g', title: 'Telnet is off', kind: 'check', met: false, tries: 0, hint: false, answer: null, verdict: null, note: '', ...over });
const aTry = (over: Partial<AiTry> = {}): AiTry => ({
  running: false, stage: 'done', started_at: '2027-01-01T10:00:00Z', finished_at: '2027-01-01T10:06:00Z', exercise_version: 1, outdated: false,
  model: 'a-model', ended: 'finished', problem: null, overall: 'It can be done.', met: 1, total: 3, time_s: 300, usage: { input_tokens: 1200, output_tokens: 300 },
  goals: [
    goal({ id: 'g1', met: true, tries: 2, verdict: 'clear' }),
    goal({ id: 'g2', title: 'Close the port', hint: true, tries: 1, verdict: 'unclear', note: '“the port” could be 22 or 23' }),
    goal({ id: 'g3', title: 'Why?', kind: 'written', answer: 'No encryption', verdict: 'clear' }),
  ],
  steps: [step({ text: 'Looking around.' }), step({ kind: 'command', text: 'ss -tln', where: 'Host A', output: 'LISTEN 0.0.0.0:23', ok: true })],
  ...over,
});
const working = () => aTry({ running: true, stage: 'work', finished_at: null, ended: null, goals: [], overall: '', met: 0 });

const sheet = () => render(<TooltipProvider><AiTrySheet view={view} /></TooltipProvider>);
const look = () => act(async () => { await vi.advanceTimersByTimeAsync(1600); });

beforeEach(() => { vi.useFakeTimers(); useAiTry.setState({ openId: null, byId: {} }); });
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); useAppStore.getState().clearBackend(); });

describe('the AI student', () => {
  it('says what it does before it is started, then shows its steps until the report', async () => {
    const get = vi.spyOn(api, 'getAiTry').mockResolvedValue(null);
    vi.spyOn(api, 'startAiTry').mockResolvedValue(aTry({ running: true, stage: 'deploy', steps: [], goals: [], ended: null }));
    await openAiTry('e1', view.title);
    sheet();
    expect(screen.getByText(/never your checks, answers or unopened hints/)).toBeInTheDocument();
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Start' })); });
    expect(screen.getByRole('status')).toHaveTextContent('Deploying a lab for it…');

    get.mockResolvedValue(working());
    await look();
    expect(screen.getByRole('status')).toHaveTextContent('Working on the exercise…');
    expect(screen.getByText('ss -tln')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument();

    const toasted = vi.spyOn(toast, 'info');
    get.mockResolvedValue(aTry());
    await look();
    expect(screen.getByText('Met 1 of 3 goals in 5 min · 1 answer for you to read · 1 unclear')).toBeInTheDocument();
    expect(toasted).not.toHaveBeenCalled(); // they are looking at it
  });

  it('reports goal by goal, with what left it guessing', async () => {
    vi.spyOn(api, 'getAiTry').mockResolvedValue(aTry({ outdated: true }));
    await openAiTry('e1', view.title);
    sheet();
    const [met, unclear, written] = screen.getAllByRole('listitem');
    expect(within(met).getByRole('img', { name: 'met' })).toBeInTheDocument();
    expect(met).toHaveTextContent('checked twice');
    expect(unclear).toHaveTextContent('Unclear');
    expect(unclear).toHaveTextContent('“the port” could be 22 or 23');
    expect(unclear).toHaveTextContent('opened the hint');
    expect(within(written).getByRole('img', { name: 'answered, for you to read' })).toBeInTheDocument();
    expect(written).toHaveTextContent('Its answer: “No encryption”');
    expect(screen.getByText('You changed the exercise since.')).toBeInTheDocument();
    expect(screen.queryByText('ss -tln')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /What it did/ }));
    expect(screen.getByText('LISTEN 0.0.0.0:23')).toBeInTheDocument();
  });

  it('tells its author when it is done and the sheet is closed', async () => {
    useAppStore.getState().setBackendInfo({ id: 't1', name: 'Lesson', status: 'idle', version: 1 });
    vi.spyOn(api, 'startAiTry').mockResolvedValue(working());
    const get = vi.spyOn(api, 'getAiTry').mockResolvedValue(working());
    const toasted = vi.spyOn(toast, 'info');
    await startAiTry('e1', view.title);
    await startAiTry('e1', view.title); // one loop, however often
    closeAiTry();
    await look();
    expect(get).toHaveBeenCalledTimes(1);
    get.mockResolvedValue(aTry({ ended: 'problem', problem: 'The lab couldn’t be deployed', goals: [], steps: [] }));
    await look();
    expect(toasted).toHaveBeenCalledWith('The AI student couldn’t go on', expect.objectContaining({ description: 'Close telnet', action: expect.objectContaining({ label: 'Read the report' }) }));
    await look();
    expect(get).toHaveBeenCalledTimes(2);

    sheetAfter();
    expect(screen.getByRole('alert')).toHaveTextContent('The lab couldn’t be deployed');
  });
});

function sheetAfter() { useAiTry.setState({ openId: 'e1' }); sheet(); }
