import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MarkdownCell } from '../MarkdownCell';

const cell = { id: 'n1', kind: 'markdown' as const, source: 'Hello' };

describe('closing an open note', () => {
  const onClose = vi.fn();
  beforeEach(() => {
    vi.useFakeTimers();
    onClose.mockReset();
    render(<><MarkdownCell tutorialId="t" cell={cell} editing open onOpen={() => {}} onClose={onClose} /><button>+ Command</button></>);
  });
  afterEach(() => vi.useRealTimers());

  it('waits for the click that left it, so the button below does not move away', () => {
    const button = screen.getByText('+ Command');
    fireEvent.pointerDown(button);
    fireEvent.blur(screen.getByLabelText('Note'));
    expect(onClose).not.toHaveBeenCalled();
    fireEvent.pointerUp(button);
    fireEvent.click(button);
    expect(onClose).not.toHaveBeenCalled();
    act(() => { vi.runAllTimers(); });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('closes at once when left with the keyboard', () => {
    fireEvent.blur(screen.getByLabelText('Note'));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
