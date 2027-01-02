import { useRef } from 'react';
import { BookOpen, ChevronRight, ClipboardCheck, Download, Ellipsis, Plus, Upload } from 'lucide-react';
import type { ExerciseView } from '@/api/client';
import { useAppStore } from '@/store';
import { useAppShallow } from '@/store/selectors';
import { AgentMark } from '@/features/agent/AgentMark';
import { askAgent } from '@/features/agent/actions';
import { useAgentStore } from '@/features/agent/agentStore';
import { Button, DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, EmptyState, IconButton, Spinner } from '@/ui';
import { editExercise, exportExercises, importExercises } from './actions';
import { countOf, isSealed, metCount, phaseOf } from './model';

/** The topology's exercises, to open one or write a new one. */
export function ExerciseHome({ author, onSave }: { author: boolean; onSave: () => void }) {
  const { exercises, loaded, backendId } = useAppShallow((s) => ({ exercises: s.exercises, loaded: s.exercisesFor === s.backendId, backendId: s.backendId }));
  const picker = useRef<HTMLInputElement>(null);
  const agent = useAgentStore((s) => s.status?.mode === 'full');
  const draftOne = () => askAgent(useAppStore.getState().topology.tutorials?.length
    ? 'Draft an exercise for this lab that checks what its tutorial teaches'
    : 'Draft an exercise for this lab about ');

  if (!backendId) {
    return (
      <EmptyState
        className="flex-1"
        icon={<ClipboardCheck />}
        title="Save the topology first"
        description="Exercises belong to a saved topology."
        action={<Button size="sm" variant="primary" onClick={onSave}>Save</Button>}
      />
    );
  }
  if (!loaded) return <div className="flex flex-1 items-center justify-center"><Spinner /></div>;

  const file = (
    <input
      ref={picker}
      type="file"
      accept="application/json,.json"
      className="hidden"
      aria-label="Exercises file"
      onChange={(e) => {
        const chosen = e.target.files?.[0];
        e.target.value = '';
        if (chosen) void importExercises(chosen);
      }}
    />
  );
  if (!exercises.length) {
    return (
      <>
        <EmptyState
          className="flex-1"
          icon={<ClipboardCheck />}
          title="No exercises yet"
          description={author
            ? 'Goals for students to reach in their own lab, checked for you.'
            : 'Your instructor has not added an exercise to this lesson.'}
          action={author ? (
            <span className="flex items-center gap-1.5">
              <Button size="sm" variant="primary" onClick={() => void editExercise(null)}><Plus /> New exercise</Button>
              {agent ? <Button size="sm" variant="ghost" onClick={draftOne}><AgentMark /> Draft one…</Button> : null}
              <Button size="sm" variant="ghost" onClick={() => picker.current?.click()}><Upload /> Import</Button>
            </span>
          ) : undefined}
        />
        {file}
      </>
    );
  }
  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      <div className="flex shrink-0 items-center justify-between gap-2 px-3 pb-1 pt-3">
        <span className="ae-label text-2xs font-semibold uppercase tracking-wide text-fg-subtle">In this {author ? 'topology' : 'lesson'}</span>
        {author ? (
          <DropdownMenu>
            <DropdownMenuTrigger asChild><IconButton label="More" size="icon-xs"><Ellipsis /></IconButton></DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              {agent ? <DropdownMenuItem onSelect={draftOne}><AgentMark /> Draft one with the agent…</DropdownMenuItem> : null}
              <DropdownMenuItem title="The exported topology leaves them out: it would give away the answers" onSelect={() => void exportExercises()}><Download /> Export exercises</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => picker.current?.click()}><Upload /> Import exercises…</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
      </div>
      <ul className="min-h-0 flex-1 overflow-y-auto px-1.5 pb-3">
        {exercises.map((e) => (
          <li key={e.id}>
            <button
              type="button"
              onClick={() => useAppStore.getState().setActiveExercise(e.id)}
              className="group flex w-full items-center gap-2.5 rounded-md px-2 py-2 text-left transition-colors hover:bg-hover focus-visible:outline-2 focus-visible:outline-ring"
            >
              <ClipboardCheck className="size-4 shrink-0 text-fg-subtle" aria-hidden />
              <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="truncate text-[13px] font-medium text-fg">{e.title}</span>
                <span className="text-2xs text-fg-muted">
                  {e.goals.length} goal{e.goals.length === 1 ? '' : 's'}{e.time_limit_min ? ` · ${e.time_limit_min} min` : ''}
                  <State view={e} />
                </span>
              </span>
              <ChevronRight className="size-3.5 shrink-0 text-fg-subtle opacity-0 transition-opacity group-hover:opacity-100" aria-hidden />
            </button>
          </li>
        ))}
      </ul>
      <TutorialsLink />
      {file}
    </div>
  );
}

/** What else there is to do here, which one wouldn't see from this list. */
function TutorialsLink() {
  const n = useAppStore((s) => s.topology.tutorials?.length ?? 0);
  if (!n) return null;
  return (
    <button type="button" onClick={() => useAppStore.getState().setTutorialsOpen(true)} className="flex shrink-0 items-center gap-2 border-t border-border px-3 py-2 text-left text-xs text-fg-muted hover:bg-hover hover:text-fg">
      <BookOpen className="size-3.5 shrink-0" aria-hidden /> {n === 1 ? 'There is a tutorial too' : `There are ${n} tutorials too`} <ChevronRight className="ml-auto size-3.5" aria-hidden />
    </button>
  );
}

function State({ view }: { view: ExerciseView }) {
  const phase = phaseOf(view);
  if (phase === 'new') return null;
  if (isSealed(view)) return <span className="text-accent"> · {countOf(view)?.says ?? 'In progress'}</span>;
  const met = `${metCount(view.goals)}/${view.goals.length} met`;
  return <span className={phase === 'submitted' ? 'text-success' : 'text-accent'}> · {phase === 'submitted' ? `Submitted, ${met}` : met}</span>;
}
