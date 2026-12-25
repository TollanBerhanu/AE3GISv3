import { beforeEach, describe, expect, it } from 'vitest';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useAppStore } from '@/store';
import { LinkConditionsSection } from '../LinkConditionsSection';

function Section() {
  const connection = useAppStore((s) => s.topology.siteConnections[0]);
  return <LinkConditionsSection connection={connection} />;
}
const stored = () => useAppStore.getState().topology.siteConnections[0].conditions;
const commit = async (label: string, text: string) => {
  const input = screen.getByLabelText(label);
  await userEvent.clear(input);
  await userEvent.type(input, `${text}{Enter}`);
};

beforeEach(() => {
  const s = useAppStore.getState();
  s.clearBackend();
  s.loadTopology({ sites: [], siteConnections: [{ id: 'c1', from: 'a', to: 'b' }] });
  render(<Section />);
});

describe('LinkConditionsSection', () => {
  it('starts as an ordinary link and turns custom once a value is typed', async () => {
    expect(screen.getByLabelText('Preset')).toHaveTextContent('LAN (no limits)');
    await commit('Delay (ms)', '25');
    expect(stored()).toEqual({ delayMs: 25 });
    expect(screen.getByLabelText('Preset')).toHaveTextContent('Custom');
    expect(screen.getByText(/ping takes about 50 ms longer/)).toBeInTheDocument();
    await commit('Delay (ms)', '0');
    expect(stored()).toBeUndefined();
    expect(screen.getByLabelText('Preset')).toHaveTextContent('LAN (no limits)');
  });

  it('keeps jitter within the delay', async () => {
    await commit('Jitter (ms)', '5');
    expect(screen.getByText('At most the delay')).toBeInTheDocument();
    expect(stored()).toBeUndefined();
    await commit('Delay (ms)', '20');
    await commit('Jitter (ms)', '10');
    await commit('Delay (ms)', '4');
    expect(stored()).toEqual({ delayMs: 4, jitterMs: 4 });
  });

  it('unfolds and takes the cursor when the link menu asks for custom values', async () => {
    useAppStore.getState().setInspectorOpen(false);
    await userEvent.click(screen.getByRole('button', { name: 'Conditions' }));
    expect(screen.queryByLabelText('Delay (ms)')).toBeNull();
    act(() => useAppStore.getState().openLinkConditions('c1'));
    expect(screen.getByLabelText('Delay (ms)')).toHaveFocus();
    expect(useAppStore.getState()).toMatchObject({ inspectorOpen: true, selection: { edgeIds: ['c1'] }, conditionsFocus: null });
    // Only once: folding it again stays folded.
    await userEvent.click(screen.getByRole('button', { name: 'Conditions' }));
    expect(screen.queryByLabelText('Delay (ms)')).toBeNull();
  });
});
