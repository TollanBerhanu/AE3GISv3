import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import type * as api from '@/api/client';
import { useAppStore } from '@/store';
import { TooltipProvider } from '@/ui';
import { AgentFrame } from '../AgentFrame';
import { useAgentStore } from '../agentStore';

vi.mock('../actions', () => ({
  loadAgentStatus: vi.fn(), loadChats: vi.fn(), newChat: vi.fn(), renameChat: vi.fn(), setAutoApprove: vi.fn(), openChat: vi.fn(), deleteChat: vi.fn(), sendMessage: vi.fn(), stopRun: vi.fn(),
}));

const frame = () => act(async () => { render(<MemoryRouter><TooltipProvider><AgentFrame><input aria-label="page" /></AgentFrame></TooltipProvider></MemoryRouter>); });
const question = () => screen.findByRole('textbox', { name: 'Message the agent' });

// The panel is loaded when it is first opened, which takes a while on a busy machine.
beforeAll(() => import('../AgentPanel'), 60_000);
beforeEach(() => {
  useAgentStore.setState({ status: { enabled: true, mode: 'full' } as api.AgentStatus, chats: [], byId: {}, draft: '' });
  useAppStore.setState({ agentOpen: false, agentChatId: null, agentListing: false });
});
afterEach(() => act(() => useAppStore.setState({ agentOpen: false })));

it('puts the cursor in the question when the panel is opened', async () => {
  await frame();
  await act(async () => { fireEvent.keyDown(window, { key: 'j', ctrlKey: true, metaKey: true }); });
  const box = await question();
  await waitFor(() => expect(box).toHaveFocus());
});

it('leaves it where it is when the panel was open all along', async () => {
  useAppStore.setState({ agentOpen: true });
  await frame();
  screen.getByLabelText('page').focus();
  await question();
  await act(async () => { await new Promise((r) => setTimeout(r, 150)); });
  expect(screen.getByLabelText('page')).toHaveFocus();
});
