import { useState } from 'react';
import { ChevronDown, ChevronUp, Ellipsis, Plus, ServerCog, Trash2 } from 'lucide-react';
import { CommitInput } from '@/shell/inspector/CommitInput';
import {
  Button, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger,
  IconButton, Input, MultiSelect, Select, Switch, type SelectOption,
} from '@/ui';
import { ensureLabel, infrastructureRules, labelColor, labelOrder, labelUses, newRule, renameLabel, type Recipe, type Rule } from '../model';
import { LabelPicker } from '../LabelPicker';
import { Card } from '../parts';

const PROTOCOLS: SelectOption<string>[] = [
  { value: 'any', label: 'any protocol' },
  { value: 'tcp', label: 'TCP' },
  { value: 'udp', label: 'UDP' },
  { value: 'icmp', label: 'ICMP' },
  { value: 'icmp6', label: 'ICMPv6' },
  { value: 'ospf', label: 'OSPF' },
  { value: 'igmp', label: 'IGMP' },
];

/** The labels in priority order, what everything else is, and rules for
 *  traffic the recipe does not script. */
export function LabelsCard({ recipe, nodeOptions, edit, problem }: {
  recipe: Recipe;
  nodeOptions: SelectOption[];
  edit: (change: (r: Recipe) => void) => void;
  problem?: boolean;
}) {
  const order = labelOrder(recipe);
  const [adding, setAdding] = useState(false);
  const hasInfra = recipe.rules.some((r) => r.label === 'infrastructure');
  const pick = nodeOptions.map((o) => ({ value: o.value, label: String(o.label) }));

  return (
    <Card
      title="Labels"
      hint={recipe.labeled ? (order.length > 1 ? 'higher in the list wins' : undefined) : 'off: the tables have no label columns'}
      problem={problem}
      action={
        <label className="flex items-center gap-1.5 text-2xs text-fg-muted">
          Label the data
          <Switch checked={recipe.labeled} onCheckedChange={(labeled) => edit((r) => { r.labeled = labeled; })} aria-label="Label the data" />
        </label>
      }
    >
      {recipe.labeled ? (
        <>
          <ul className="space-y-0.5">
            {order.map((name, i) => {
              const uses = labelUses(recipe, name);
              return (
                <li key={name} className="group/label flex items-center gap-1.5 rounded-md pl-1 hover:bg-hover/60">
                  <span className="size-2.5 shrink-0 rounded-full" style={{ background: labelColor(order, name, recipe.default_label) }} aria-hidden />
                  <div className="min-w-0 flex-1">
                    <CommitInput
                      className="h-6 border-transparent bg-transparent px-1 text-xs font-medium hover:border-border focus:bg-surface"
                      value={name}
                      onCommit={(to) => edit((r) => { ensureLabel(r, name); renameLabel(r, name, to); })}
                      validate={(v) => (!v.trim() ? 'A label needs a name' : v.trim() !== name && order.includes(v.trim()) ? 'That label exists' : null)}
                      aria-label={`Label ${name}`}
                    />
                  </div>
                  <span className="shrink-0 text-2xs tabular-nums text-fg-subtle">{uses ? `${uses} use${uses === 1 ? '' : 's'}` : 'unused'}</span>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <IconButton label={`${name}: actions`} size="icon-xs" className="opacity-60 group-hover/label:opacity-100"><Ellipsis /></IconButton>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem disabled={i === 0} onSelect={() => edit((r) => { move(r, order, i, -1); })}><ChevronUp /> Higher priority</DropdownMenuItem>
                      <DropdownMenuItem disabled={i === order.length - 1} onSelect={() => edit((r) => { move(r, order, i, 1); })}><ChevronDown /> Lower priority</DropdownMenuItem>
                      <DropdownMenuSeparator />
                      <DropdownMenuItem variant="danger" onSelect={() => edit((r) => { removeLabel(r, name); })}>
                        <Trash2 /> {uses ? `Remove (${uses} item${uses === 1 ? '' : 's'} lose${uses === 1 ? 's' : ''} it)` : 'Remove'}
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </li>
              );
            })}
          </ul>
          {adding ? (
            <NewLabel
              taken={order}
              onDone={(v) => { setAdding(false); if (v) edit((r) => { ensureLabel(r, v); }); }}
            />
          ) : (
            <Button size="xs" variant="ghost" onClick={() => setAdding(true)}><Plus /> Label</Button>
          )}
          <div className="flex flex-wrap items-center gap-1.5 text-2xs text-fg-muted">
            <span>Anything nothing explains is</span>
            <div className="w-32">
              <CommitInput
                className="h-6 text-xs"
                value={recipe.default_label}
                onCommit={(v) => edit((r) => { r.default_label = v.trim() || 'unlabeled'; })}
                validate={(v) => (order.includes(v.trim()) ? 'Pick a name not in the list' : null)}
                aria-label="Default label"
              />
            </div>
          </div>

          <div className="space-y-1.5 pt-1">
            <div className="flex items-center gap-2">
              <span className="text-2xs font-medium uppercase tracking-wide text-fg-muted">Traffic you didn't script</span>
              <span className="h-px flex-1 bg-border" />
              {!hasInfra ? (
                <Button size="xs" variant="ghost" onClick={() => edit((r) => { r.rules.push(...infrastructureRules()); ensureLabel(r, 'infrastructure'); })} title="OSPF, IGMP and ICMPv6 housekeeping">
                  <ServerCog /> Lab infrastructure
                </Button>
              ) : null}
              <Button size="xs" variant="ghost" onClick={() => edit((r) => { r.rules.push(newRule(order[0] ?? '')); })}><Plus /> Rule</Button>
            </div>
            {recipe.rules.length === 0 ? (
              <p className="text-2xs text-fg-subtle">E.g. routing between the routers, or a service you did not start. Activities win over rules.</p>
            ) : (
              recipe.rules.map((rule, i) => (
                <RuleRow
                  key={rule.id}
                  rule={rule}
                  order={order}
                  defaultLabel={recipe.default_label}
                  nodes={pick}
                  onChange={(change) => edit((r) => { change(r.rules[i]); ensureLabel(r, r.rules[i].label); })}
                  onRemove={() => edit((r) => { r.rules.splice(i, 1); })}
                />
              ))
            )}
          </div>
        </>
      ) : null}
    </Card>
  );
}

/** Move a label up or down: the list is written out whole, so labels only used by items join it. */
function move(r: Recipe, order: string[], i: number, d: number) {
  const next = [...order];
  [next[i], next[i + d]] = [next[i + d], next[i]];
  const colors = new Map(r.labels.map((l) => [l.name, l.color ?? '']));
  r.labels = next.map((name) => ({ name, color: colors.get(name) ?? '' }));
}

function removeLabel(r: Recipe, name: string) {
  r.labels = r.labels.filter((l) => l.name !== name);
  for (const x of [...r.background, ...r.steps]) if (x.label === name) x.label = '';
  r.rules = r.rules.filter((x) => x.label !== name);
}

function RuleRow({ rule, order, defaultLabel, nodes, onChange, onRemove }: {
  rule: Rule;
  order: string[];
  defaultLabel: string;
  nodes: { value: string; label: string }[];
  onChange: (change: (r: Rule) => void) => void;
  onRemove: () => void;
}) {
  const [more, setMore] = useState(rule.protocol !== 'any' || rule.port != null);
  return (
    <div className="group/rule space-y-1 rounded-md border border-border bg-surface p-1.5 text-2xs text-fg-muted">
      <div className="flex items-center gap-1">
        <span className="shrink-0">Between</span>
        <MultiSelect size="sm" className="min-w-0 flex-1" value={rule.from_nodes ?? []} onValueChange={(v) => onChange((x) => { x.from_nodes = v.length ? v : null; })} options={nodes} placeholder="any device" aria-label="Between" />
        <IconButton label="Remove rule" size="icon-xs" className="opacity-50 group-hover/rule:opacity-100" onClick={onRemove}><Trash2 /></IconButton>
      </div>
      <div className="flex items-center gap-1">
        <span className="shrink-0">and</span>
        <MultiSelect size="sm" className="min-w-0 flex-1" value={rule.to_nodes ?? []} onValueChange={(v) => onChange((x) => { x.to_nodes = v.length ? v : null; })} options={nodes} placeholder="any device" aria-label="And" />
      </div>
      <div className="flex flex-wrap items-center gap-1">
        {more ? (
          <>
            <span>over</span>
            <Select size="sm" className="h-6 w-auto min-w-20 text-xs" value={String(rule.protocol)} onValueChange={(protocol) => onChange((x) => { x.protocol = protocol as Rule['protocol']; })} options={PROTOCOLS} aria-label="Protocol" />
            <span>port</span>
            <input
              type="number"
              min={0}
              max={65535}
              className="h-6 w-16 rounded-md border border-border bg-surface px-1 text-right text-xs tabular-nums text-fg outline-none focus:border-accent"
              value={rule.port ?? ''}
              placeholder="any"
              onChange={(e) => onChange((x) => { x.port = e.target.value === '' ? null : Math.min(Math.max(Math.round(Number(e.target.value)), 0), 65535); })}
              aria-label="Port"
            />
          </>
        ) : (
          <button type="button" className="text-accent hover:underline" onClick={() => setMore(true)}>protocol, port</button>
        )}
        <span>is</span>
        <LabelPicker value={rule.label} order={order} defaultLabel={defaultLabel} allowNone={false} onChange={(label) => onChange((x) => { x.label = label; })} />
      </div>
    </div>
  );
}

/** Type a new label's name: Enter adds it, Escape or an empty field cancels. */
function NewLabel({ taken, onDone }: { taken: string[]; onDone: (name: string) => void }) {
  const [draft, setDraft] = useState('');
  const name = draft.trim();
  const dupe = taken.includes(name);
  const finish = () => onDone(dupe ? '' : name);
  return (
    <div className="space-y-0.5">
      <Input
        autoFocus
        className="h-6 text-xs"
        value={draft}
        placeholder="e.g. recon, scada-poll, exfiltration"
        aria-label="New label"
        aria-invalid={dupe || undefined}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={finish}
        onKeyDown={(e) => {
          if (e.key === 'Enter') { e.preventDefault(); finish(); }
          if (e.key === 'Escape') onDone('');
        }}
      />
      {dupe ? <span className="text-2xs text-danger">That label exists</span> : null}
    </div>
  );
}
