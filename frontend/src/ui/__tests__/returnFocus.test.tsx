import { useState } from 'react';
import { describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { Dialog } from '../Dialog';
import { Sheet } from '../Sheet';

function Page({ as: Panel }: { as: typeof Dialog | typeof Sheet }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>Labs</button>
      <Panel open={open} onOpenChange={setOpen} title="Panel"><button type="button">First</button></Panel>
    </>
  );
}

describe('a panel opened by a button', () => {
  it.each([['dialog', Dialog], ['sheet', Sheet]] as const)('gives the keyboard back to it: %s', async (_, as) => {
    vi.useFakeTimers();
    render(<Page as={as} />);
    const button = screen.getByText('Labs');
    button.focus();
    fireEvent.click(button);
    expect(screen.getByRole('dialog')).toContainElement(document.activeElement as HTMLElement);
    fireEvent.keyDown(document.activeElement!, { key: 'Escape' });
    await act(async () => { vi.runAllTimers(); });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(button).toHaveFocus();
    vi.useRealTimers();
  });

  it('a sheet starts on itself, so that the first Esc is not a tooltip’s', () => {
    render(<Page as={Sheet} />);
    fireEvent.click(screen.getByText('Labs'));
    expect(screen.getByRole('dialog')).toHaveFocus();
  });
});
