import { X } from 'lucide-react';
import { IconButton, Spinner } from '@/ui';
import { CommitTextarea } from './CommitTextarea';
import { Markdown } from './Markdown';

/** What a step's command does. */
export function Explanation({ text }: { text: string }) {
  return <Markdown source={text} className="text-xs" />;
}

/** …while the model writes it. */
export function Explaining() {
  return (
    <span role="status" className="flex items-center gap-1.5 text-xs text-fg-muted">
      <Spinner className="size-3" /> Explaining…
    </span>
  );
}

/** The same text in edit mode: the author reviews and edits it as Markdown. */
export function ExplanationEditor({ value, onCommit }: { value: string; onCommit: (text: string) => void }) {
  return (
    <>
      <div className="flex items-center justify-between pl-1.5">
        <span className="text-2xs text-fg-subtle">Explanation</span>
        <IconButton label="Remove explanation" size="icon-xs" onClick={() => onCommit('')}><X /></IconButton>
      </div>
      <CommitTextarea
        className="border-transparent bg-transparent px-1.5 py-1 text-xs hover:border-border focus:bg-surface"
        value={value}
        onCommit={onCommit}
        aria-label="Explanation"
      />
    </>
  );
}
