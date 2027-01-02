import { useEffect, useRef } from 'react';
import { useAppStore } from '@/store';
import { choiceOf, cleanConditions, CONDITION_CHOICES } from '@/lib/linkConditions';
import type { Connection, LinkConditions } from '@/types/topology';
import { Select } from '@/ui';
import { CommitInput } from './CommitInput';
import { Row, Section } from './Section';

const FIELDS: { key: keyof LinkConditions; label: string; max: number; placeholder: string }[] = [
  { key: 'delayMs', label: 'Delay (ms)', max: 10_000, placeholder: '0' },
  { key: 'jitterMs', label: 'Jitter (ms)', max: 10_000, placeholder: '0' },
  { key: 'lossPct', label: 'Loss (%)', max: 100, placeholder: '0' },
  { key: 'rateMbit', label: 'Bandwidth (Mbit/s)', max: 10_000, placeholder: 'No limit' },
];

/** Delay, jitter, loss and bandwidth of a link: a preset, or any values. */
export function LinkConditionsSection({ connection }: { connection: Connection }) {
  const id = connection.id!;
  const deployed = useAppStore((s) => s.deployStatus === 'deployed');
  const error = useAppStore((s) => s.linkErrors[id]);
  const c = cleanConditions(connection.conditions);
  const set = (next: LinkConditions | undefined) => useAppStore.getState().updateConnection(id, { conditions: cleanConditions(next) });
  const selected = choiceOf(c);

  // "Custom…" in the link's menu leads here: unfold, and put the cursor in the first field.
  const requested = useAppStore((s) => s.conditionsFocus === id);
  const first = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!requested) return;
    first.current?.focus();
    first.current?.select();
    useAppStore.getState().setConditionsFocus(null);
  }, [requested]);

  const commit = (key: keyof LinkConditions, text: string) => {
    const next = { ...c, [key]: Number(text) };
    // Jitter varies the delay, so it can't be larger.
    if (key === 'delayMs' && next.jitterMs) next.jitterMs = Math.min(next.jitterMs, next.delayMs ?? 0);
    set(next);
  };
  const problem = (key: keyof LinkConditions, max: number, text: string) => {
    const n = Number(text);
    if (!Number.isFinite(n) || n < 0 || n > max) return `Enter 0 to ${max}`;
    if (key === 'jitterMs' && n > (c?.delayMs ?? 0)) return 'At most the delay';
    if (key === 'rateMbit' && n > 0 && n < 0.001) return 'At least 0.001';
    return null;
  };

  return (
    <Section title="Conditions" reveal={requested}>
      <Select
        aria-label="Preset"
        value={selected}
        onValueChange={(v) => set(CONDITION_CHOICES.find((x) => x.id === v)?.conditions)}
        options={[
          ...CONDITION_CHOICES.map((x) => ({ value: x.id as string, label: x.name })),
          // Any other values; reached by typing them below.
          ...(selected === 'custom' ? [{ value: 'custom', label: 'Custom' }] : []),
        ]}
      />
      <div className="grid grid-cols-2 gap-x-2 gap-y-3">
        {FIELDS.map((f) => (
          <Row key={f.key} label={f.label}>
            {(id) => (
              <CommitInput
                id={id}
                ref={f.key === 'delayMs' ? first : undefined}
                inputMode="decimal"
                value={c?.[f.key] ? String(c[f.key]) : ''}
                placeholder={f.placeholder}
                onCommit={(v) => commit(f.key, v)}
                validate={(v) => problem(f.key, f.max, v)}
              />
            )}
          </Row>
        ))}
      </div>
      {deployed && error ? (
        <p className="rounded-md bg-warning-soft p-2 text-2xs text-warning">Not applied. {error}.</p>
      ) : c?.delayMs || deployed ? (
        <p className="text-2xs text-fg-subtle">
          {c?.delayMs ? `Each way, so a ping takes about ${2 * c.delayMs} ms longer. ` : ''}
          {deployed ? 'Applies to the running lab right away.' : ''}
        </p>
      ) : null}
    </Section>
  );
}
