import { useState } from 'react';
import { ArrowRight, ChevronDown, ChevronUp, Plus, ServerCog, Tags, Trash2 } from 'lucide-react';
import { CommitInput } from '@/shell/inspector/CommitInput';
import {
  Button, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, IconButton, Input, Popover, PopoverContent, PopoverTrigger,
  Select, Switch, Tooltip, type SelectOption,
} from '@/ui';
import { ensureLabel, infrastructureRules, labelColor, labelOrder, labelUses, moveLabel, newRule, removeLabel, renameLabel, type Recipe, type RecipeContext, type Rule } from '../model';
import { LabelPicker } from '../LabelPicker';
import { Card, FieldLabel, LabelChip } from '../parts';
import { TargetPicker } from '../TargetPicker';

const PROTOCOLS: SelectOption<string>[] = [
  { value: 'any', label: 'Any protocol' },
  { value: 'tcp', label: 'TCP' },
  { value: 'udp', label: 'UDP' },
  { value: 'icmp', label: 'ICMP' },
  { value: 'icmp6', label: 'ICMPv6' },
  { value: 'ospf', label: 'OSPF' },
  { value: 'igmp', label: 'IGMP' },
];

const SUBTITLE = 'What each flow of the dataset is called. An activity item labels the traffic it starts; rules and the default name the rest.';

const TIPS = {
  card: 'Traffic an activity starts gets that activity’s label. Rules label the rest, the first matching rule winning; anything left gets the default label.',
  labels: 'Rename, reorder or remove labels. When several labels match the same traffic, the one higher in this list wins.',
  rule: 'Traffic between these devices, in either direction (empty: any device).',
  rest: 'The label of traffic no activity and no rule explains.',
  rules: 'For traffic no activity item started, e.g. routing chatter or a service you did not script. The first rule that matches wins.',
};

/** How traffic gets labelled beyond the activities: rules, then the default label. */
export function LabelsCard({ recipe, ctx, edit, problem }: {
  recipe: Recipe;
  ctx: RecipeContext;
  edit: (change: (r: Recipe) => void) => void;
  problem?: boolean;
}) {
  const order = labelOrder(recipe);
  const hasInfra = recipe.rules.some((r) => r.label === 'infrastructure');
  return (
    <Card
      title="Labeling"
      step={3}
      subtitle={SUBTITLE}
      tip={TIPS.card}
      problem={problem}
      action={
        <label className="flex cursor-default items-center gap-1.5 text-2xs text-fg-muted">
          Label traffic
          <Switch checked={recipe.labeled} onCheckedChange={(labeled) => edit((r) => { r.labeled = labeled; })} aria-label="Labeling on" />
        </label>
      }
    >
      {recipe.labeled ? (
        <>
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1">
            <FieldLabel tip={TIPS.labels}>Labels</FieldLabel>
            {order.length ? (
              order.map((name) => <LabelChip key={name} label={name} order={order} defaultLabel={recipe.default_label} />)
            ) : (
              <span className="text-2xs text-fg-subtle">none yet (pick one on an activity item)</span>
            )}
            <LabelsPopover recipe={recipe} order={order} edit={edit} />
          </div>
          <div className="space-y-1.5 border-t border-border/70 pt-2">
            <div className="flex items-center gap-2">
              <FieldLabel tip={TIPS.rules}>Rules</FieldLabel>
              <span className="text-2xs text-fg-subtle">for traffic no activity started</span>
            </div>
            {recipe.rules.length ? (
              recipe.rules.map((rule, i) => (
                <RuleRow
                  key={rule.id}
                  rule={rule}
                  recipe={recipe}
                  ctx={ctx}
                  order={order}
                  onChange={(change) => edit((r) => { change(r.rules[i]); ensureLabel(r, r.rules[i].label); })}
                  onRemove={() => edit((r) => { r.rules.splice(i, 1); })}
                />
              ))
            ) : (
              <p className="text-2xs text-fg-subtle">No rules: that traffic gets ‘{recipe.default_label}’.</p>
            )}
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button size="xs" variant="ghost"><Plus /> Rule</Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start">
                <DropdownMenuItem onSelect={() => edit((r) => { r.rules.push(newRule(order[0] ?? '')); })}><Plus /> Custom rule</DropdownMenuItem>
                <DropdownMenuItem disabled={hasInfra} onSelect={() => edit((r) => { r.rules.push(...infrastructureRules()); ensureLabel(r, 'infrastructure'); })}>
                  <ServerCog /> Infrastructure (OSPF, IGMP, ICMPv6)
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
          <div className="flex items-center gap-2 border-t border-border/70 pt-2">
            <FieldLabel tip={TIPS.rest}>Everything else</FieldLabel>
            <ArrowRight className="size-3 text-fg-subtle" aria-hidden />
            <div className="w-36">
              <CommitInput
                className="h-6 text-xs"
                value={recipe.default_label}
                onCommit={(v) => edit((r) => { r.default_label = v.trim() || 'unlabeled'; })}
                validate={(v) => (order.includes(v.trim()) ? 'Already a label' : null)}
                aria-label="Default label"
              />
            </div>
          </div>
        </>
      ) : (
        <p className="text-2xs text-fg-subtle">Off: the dataset is built without a label column.</p>
      )}
    </Card>
  );
}

/** The labels in priority order: rename, move, remove, add. */
function LabelsPopover({ recipe, order, edit }: { recipe: Recipe; order: string[]; edit: (change: (r: Recipe) => void) => void }) {
  const [adding, setAdding] = useState(false);
  return (
    <Popover>
      <Tooltip content={<span className="block max-w-56 whitespace-normal">{TIPS.labels}</span>} side="top">
        <PopoverTrigger asChild>
          <Button size="xs" variant="ghost" className="ml-auto"><Tags /> Edit labels</Button>
        </PopoverTrigger>
      </Tooltip>
      <PopoverContent className="w-72 space-y-1.5 p-2" align="end">
        <p className="px-1 text-2xs text-fg-muted">Higher wins when several match.</p>
        {order.length ? (
          <ul className="space-y-0.5">
            {order.map((name, i) => {
              const uses = labelUses(recipe, name);
              return (
                <li key={name} className="group/label flex items-center gap-1 rounded-md pl-1 hover:bg-hover/60">
                  <span className="size-2.5 shrink-0 rounded-full" style={{ background: labelColor(order, name, recipe.default_label) }} aria-hidden />
                  <div className="min-w-0 flex-1">
                    <CommitInput
                      className="h-6 border-transparent bg-transparent px-1 text-xs font-medium hover:border-border focus:bg-surface"
                      value={name}
                      onCommit={(to) => edit((r) => { ensureLabel(r, name); renameLabel(r, name, to); })}
                      validate={(v) => (!v.trim() ? 'Name required' : v.trim() !== name && order.includes(v.trim()) ? 'Already exists' : null)}
                      aria-label={`Label ${name}`}
                    />
                  </div>
                  <span className="shrink-0 text-2xs tabular-nums text-fg-subtle">{uses || ''}</span>
                  <IconButton label={`${name}: higher`} size="icon-xs" disabled={i === 0} onClick={() => edit((r) => { moveLabel(r, i, -1); })}><ChevronUp /></IconButton>
                  <IconButton label={`${name}: lower`} size="icon-xs" disabled={i === order.length - 1} onClick={() => edit((r) => { moveLabel(r, i, 1); })}><ChevronDown /></IconButton>
                  <IconButton label={`Remove ${name}`} size="icon-xs" onClick={() => edit((r) => { removeLabel(r, name); })}><Trash2 /></IconButton>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="px-1 text-2xs text-fg-subtle">None yet.</p>
        )}
        {adding ? (
          <NewLabel taken={order} onDone={(v) => { setAdding(false); if (v) edit((r) => { ensureLabel(r, v); }); }} />
        ) : (
          <Button size="xs" variant="ghost" onClick={() => setAdding(true)}><Plus /> New label</Button>
        )}
      </PopoverContent>
    </Popover>
  );
}

function RuleRow({ rule, recipe, ctx, order, onChange, onRemove }: {
  rule: Rule;
  recipe: Recipe;
  ctx: RecipeContext;
  order: string[];
  onChange: (change: (r: Rule) => void) => void;
  onRemove: () => void;
}) {
  return (
    <div className="group/rule space-y-1 rounded-md border border-border bg-surface p-1.5" role="group" aria-label="Rule">
      <div className="flex items-start gap-1.5">
        <div className="w-14 shrink-0 pt-1 leading-4"><FieldLabel tip={TIPS.rule}>Between</FieldLabel></div>
        <TargetPicker className="flex-1" value={rule.a} onChange={(t) => onChange((x) => { x.a = t; })} groups={recipe.groups} ctx={ctx} ariaLabel="Between" emptyText="Any device" />
        <IconButton label="Remove rule" size="icon-xs" className="opacity-50 group-hover/rule:opacity-100" onClick={onRemove}><Trash2 /></IconButton>
      </div>
      <div className="flex items-start gap-1.5">
        <div className="w-14 shrink-0 pt-1 leading-4"><FieldLabel>and</FieldLabel></div>
        <TargetPicker className="flex-1" value={rule.b} onChange={(t) => onChange((x) => { x.b = t; })} groups={recipe.groups} ctx={ctx} ariaLabel="And" emptyText="Any device" />
      </div>
      <div className="flex flex-wrap items-center gap-1.5 pl-[3.875rem]">
        <Select size="sm" className="h-6 w-auto min-w-24 text-xs" value={String(rule.protocol)} onValueChange={(protocol) => onChange((x) => { x.protocol = protocol as Rule['protocol']; })} options={PROTOCOLS} aria-label="Protocol" />
        <input
          type="number"
          min={0}
          max={65535}
          className="h-6 w-20 rounded-md border border-border bg-surface px-1.5 text-xs tabular-nums text-fg outline-none placeholder:text-fg-subtle focus:border-accent"
          value={rule.port ?? ''}
          placeholder="Any port"
          onChange={(e) => onChange((x) => { x.port = e.target.value === '' ? null : Math.min(Math.max(Math.round(Number(e.target.value)), 0), 65535); })}
          aria-label="Port"
        />
        <ArrowRight className="size-3 text-fg-subtle" aria-hidden />
        <LabelPicker value={rule.label} order={order} defaultLabel={recipe.default_label} allowNone={false} onChange={(label) => onChange((x) => { x.label = label; })} />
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
        placeholder="Label name"
        aria-label="New label"
        aria-invalid={dupe || undefined}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={finish}
        onKeyDown={(e) => {
          if (e.key === 'Enter') { e.preventDefault(); finish(); }
          if (e.key === 'Escape') onDone('');
        }}
      />
      {dupe ? <span className="text-2xs text-danger">Already exists</span> : null}
    </div>
  );
}
