import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { useAppStore } from '@/store';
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

  it('keeps what was typed when it is left with Esc', () => {
    const save = vi.fn();
    const was = useAppStore.getState().updateTutorialCell;
    act(() => useAppStore.setState({ updateTutorialCell: save }));
    const note = screen.getByLabelText('Note');
    note.focus();
    fireEvent.change(note, { target: { value: 'Hello, class' } });
    fireEvent.keyDown(note, { key: 'Escape' });
    expect(save).toHaveBeenCalledWith('t', 'n1', { source: 'Hello, class' });
    expect(onClose).toHaveBeenCalledTimes(1);
    act(() => useAppStore.setState({ updateTutorialCell: was }));
  });

  it('closes at once when left with the keyboard', () => {
    fireEvent.blur(screen.getByLabelText('Note'));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
