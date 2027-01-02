// Tutorial actions: plain functions over the store, callable from the panel,
// the top bar and ⌘K. Running a command types it into the node's normal
// terminal (its dock tab), so later steps run inside whatever earlier ones
// started — an ssh, a python REPL, a root shell.
import * as api from '@/api/client';
import { useAppStore } from '@/store';
import { terminalTabId } from '@/store/slices/dockSlice';
import { locate } from '@/lib/topology';
import { sendMessage } from '@/features/agent/actions';
import { useAgentStore } from '@/features/agent/agentStore';
import type { TopologyData } from '@/types/topology';
import { toast } from '@/ui';
import { commandsBefore, explanationOf, nextCell } from './model';

/** Show the Tutorials section of the right column. */
export function openTutorialsPanel(): void {
  useAppStore.getState().setTutorialsOpen(true);
}

/** Add a tutorial and open it, ready to write. */
export function createTutorial(): string {
  const st = useAppStore.getState();
  const id = st.addTutorial();
  st.openTutorial(id, { edit: true });
  return id;
}

/** Why a command can't run right now, or null when it can. */
export function runBlocker(): string | null {
  const { deployStatus, backendId } = useAppStore.getState();
  return deployStatus === 'deployed' && backendId ? null : 'Deploy the topology to run steps';
}

/** Type a command cell into its node's terminal and press Enter. Resolves
 *  true once sent (it does not wait for the command to finish). `follow`: the keyboard
 *  goes to the terminal too, for whoever clicked and types on there. `anyway`: also into a
 *  program that has the whole screen. */
export async function runTutorialCell(tutorialId: string, cellId: string, { follow = false, anyway = false } = {}): Promise<boolean> {
  const st = useAppStore.getState();
  const cell = (st.topology as TopologyData).tutorials?.find((t) => t.id === tutorialId)?.cells.find((c) => c.id === cellId);
  if (cell?.kind !== 'command' || !cell.command.trim()) return false;
  const blocked = runBlocker();
  if (blocked) {
    toast.error(blocked);
    return false;
  }
  const hit = locate(st.topology, cell.containerId);
  if (hit?.kind !== 'container') {
    toast.error('This step’s node no longer exists', { description: 'Edit the tutorial to pick another node.' });
    return false;
  }
  const node = hit.container;
  st.openTerminal(node, { focus: follow });
  // xterm loads with the first terminal, not with the editor.
  const { acquireSession } = await import('@/features/terminal/sessions');
  const session = acquireSession(terminalTabId(node.id), node.id);
  const sent = (await session.whenReady())
    ? session.runTracked(cell.command, (end) => {
        // Back at the prompt (or the shell closed, and with it our view of the run).
        const key = `${tutorialId}:${cellId}`;
        const stopped = stopping.delete(key);
        useAppStore.getState().setCellStatus(tutorialId, cellId, end ? { state: 'done', exit: end.exit, ...(stopped ? { stopped } : {}) } : { state: 'sent' });
      }, { anyway })
    : 'offline';
  if (sent === 'offline') {
    toast.error(`Couldn't reach ${node.name}'s shell`, { description: 'Check the terminal tab for details.' });
    return false;
  }
  if (sent === 'taken') {
    toast.warning(`${node.name}'s terminal is showing a program, such as an editor`, {
      description: 'The command would be typed into it. Leave the program first, then run the step.',
      // tmux, started by hand, looks the same from here.
      action: { label: 'Type it anyway', onClick: () => void runTutorialCell(tutorialId, cellId, { follow, anyway: true }) },
    });
    return false;
  }
  const after = useAppStore.getState();
  after.markCellRun(tutorialId, cellId);
  after.setCellStatus(tutorialId, cellId, { state: sent === 'tracked' ? 'running' : 'sent' });
  return true;
}

/** Cells whose Stop was pressed and whose run hasn't ended yet. */
const stopping = new Set<string>();

/** Press Ctrl-C in the terminal a running cell was typed into. */
export async function stopTutorialCell(tutorialId: string, cellId: string): Promise<boolean> {
  const st = useAppStore.getState();
  const cell = (st.topology as TopologyData).tutorials?.find((t) => t.id === tutorialId)?.cells.find((c) => c.id === cellId);
  if (cell?.kind !== 'command') return false;
  const { getSession } = await import('@/features/terminal/sessions');
  const sent = getSession(terminalTabId(cell.containerId))?.interrupt() ?? false;
  if (sent) stopping.add(`${tutorialId}:${cellId}`);
  return sent;
}

function commandCell(tutorialId: string, cellId: string) {
  const tutorial = (useAppStore.getState().topology as TopologyData).tutorials?.find((t) => t.id === tutorialId);
  const cell = tutorial?.cells.find((c) => c.id === cellId);
  return tutorial && cell?.kind === 'command' ? { tutorial, cell } : null;
}

/** Ask the model what a step's command does. An author's goes into the step, to
 *  review and save; a student's is kept beside it for this session. Resolves
 *  true once there is a text for the command as it now stands. */
export async function explainTutorialCell(tutorialId: string, cellId: string, keep: 'step' | 'session'): Promise<boolean> {
  const asked = commandCell(tutorialId, cellId);
  if (!asked) return false;
  const { command } = asked.cell;
  try {
    const text = await api.explainCommand(command, commandsBefore(asked.tutorial, asked.cell), useAppStore.getState().backendId);
    // The command changed while the model wrote: this explains the old one.
    if (commandCell(tutorialId, cellId)?.cell.command !== command) return false;
    if (keep === 'step') useAppStore.getState().updateTutorialCell(tutorialId, cellId, { explanation: text });
    else useAppStore.getState().setTutorExplanation(cellId, { command, text });
    return true;
  } catch (err) {
    toast.error("Couldn't explain this command", { description: api.errorMessage(err) });
    return false;
  }
}

/** Ask the tutor about a step's command. The first question opens a chat named
 *  after the command, later ones go on in it. Resolves false if none was sent. */
export async function askAboutTutorialCell(tutorialId: string, cellId: string, question: string): Promise<boolean> {
  const asked = commandCell(tutorialId, cellId);
  if (!asked) return false;
  const { command } = asked.cell;
  const { stepChats, setStepChat, tutorExplanations } = useAppStore.getState();
  const known = stepChats[cellId];
  // Deleted from the tutor's panel since: start over.
  const chatId = known && useAgentStore.getState().byId[known] ? known : null;
  const sent = await sendMessage(chatId, question, {
    step: { command, before: commandsBefore(asked.tutorial, asked.cell), explanation: explanationOf(asked.cell, tutorExplanations) },
    onChat: (id) => setStepChat(cellId, id),
  });
  return sent !== null;
}

/** Run the step after the one run last (the first, if none has). */
export async function runNextStep(tutorialId: string, options?: { follow?: boolean }): Promise<boolean> {
  const st = useAppStore.getState();
  const tutorial = (st.topology as TopologyData).tutorials?.find((t) => t.id === tutorialId);
  const next = tutorial ? nextCell(tutorial, st.tutorialProgress[tutorialId]) : null;
  return next ? runTutorialCell(tutorialId, next.id, options) : false;
}
