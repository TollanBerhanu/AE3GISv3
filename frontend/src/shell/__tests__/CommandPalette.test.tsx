import { expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { useAppStore } from '@/store';
import { AddEntityProvider } from '@/features/topology/AddEntityProvider';
import { TooltipProvider } from '@/ui';
import { CommandPalette } from '../CommandPalette';

it('gives the keyboard back to where it was, a terminal for one', async () => {
  render(
    <MemoryRouter>
      <TooltipProvider>
        <AddEntityProvider>
          <textarea aria-label="terminal" />
          <CommandPalette scope={{ level: 'root' }} onNavigate={vi.fn()} onSave={vi.fn()} onDeploy={vi.fn()} />
        </AddEntityProvider>
      </TooltipProvider>
    </MemoryRouter>,
  );
  const terminal = screen.getByLabelText('terminal');
  act(() => terminal.focus());
  act(() => useAppStore.getState().setCommandPaletteOpen(true));
  await waitFor(() => expect(screen.getByRole('combobox')).toHaveFocus());
  fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
  await waitFor(() => expect(terminal).toHaveFocus());
});
