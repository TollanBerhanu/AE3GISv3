import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { ArrowUp, Square } from 'lucide-react';
import { useAppStore } from '@/store';
import { AgentMark } from '@/features/agent/AgentMark';
import { openChat, stopRun } from '@/features/agent/actions';
import { useAgentStore } from '@/features/agent/agentStore';
import { ChatMessages } from '@/features/agent/ChatView';
import { INSTRUCTOR_READS } from '@/features/agent/notice';
import { Button, IconButton } from '@/ui';
import { askAboutTutorialCell } from './actions';

/** A student's questions about a step, answered under it. They are a tutor chat
 *  like any other: saved, in the tutor's history, readable by the instructor. */
export function AskTutor({ tutorialId, cellId, onExplain }: { tutorialId: string; cellId: string; onExplain?: () => void }) {
  const chatId = useAppStore((s) => s.stepChats[cellId]);
  const chat = useAgentStore((s) => (chatId ? s.byId[chatId] : undefined));
  const [text, setText] = useState('');
  const [starting, setStarting] = useState(false);
  const ref = useRef<HTMLTextAreaElement>(null);
  const running = !!chat?.run;
  const busy = starting || running;

  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 120)}px`;
  }, [text]);

  // Asking pushes the answer below the panel's edge: follow it as it is written,
  // until its question reaches the top (a long answer is read from there), or
  // until the student scrolls.
  const messages = useRef<HTMLDivElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const following = useRef(false);
  const tail = `${chat?.messages.length ?? 0}:${chat?.run?.text.length ?? 0}:${Object.keys(chat?.tools ?? {}).length}:${chat?.sending ?? ''}:${running}`;
  useEffect(() => {
    if (!following.current) return;
    box.current?.scrollIntoView?.({ block: 'nearest' });
    [...(messages.current?.querySelectorAll('[data-user-message]') ?? [])].at(-1)?.scrollIntoView?.({ block: 'nearest' });
  }, [tail]);
  useEffect(() => {
    const stop = () => { following.current = false; };
    window.addEventListener('wheel', stop, { passive: true });
    window.addEventListener('touchmove', stop, { passive: true });
    return () => {
      window.removeEventListener('wheel', stop);
      window.removeEventListener('touchmove', stop);
    };
  }, []);

  const ask = async () => {
    const question = text.trim();
    if (!question || busy) return;
    setText('');
    setStarting(true);
    following.current = true;
    try {
      if (!(await askAboutTutorialCell(tutorialId, cellId, question))) setText(question);
    } finally {
      setStarting(false);
    }
  };

  return (
    <div className="space-y-2">
      {onExplain ? (
        <Button size="xs" variant="secondary" onClick={onExplain}><AgentMark /> Explain this command</Button>
      ) : null}
      {chatId && chat ? (
        // The explanation's size, not the wider chat panel's.
        <div ref={messages} className="[&_.ae-agent-reply]:text-xs [&_[data-user-message]>div]:text-xs">
          <ChatMessages chatId={chatId} state={chat} />
        </div>
      ) : null}
      <div ref={box} className="flex items-end gap-1 rounded-md border border-border bg-surface p-0.5 focus-within:border-accent">
        <textarea
          ref={ref}
          rows={1}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            // Shift+Enter is a new line here, not the step's Run.
            e.stopPropagation();
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void ask();
            }
          }}
          placeholder={chat ? 'Ask another question…' : 'Ask a question…'}
          aria-label="Question about this command"
          className="min-h-6 min-w-0 flex-1 resize-none bg-transparent px-1.5 py-1 text-xs text-fg outline-none placeholder:text-fg-subtle"
        />
        {running && chatId ? (
          <IconButton label="Stop the tutor" size="icon-xs" variant="danger-soft" onClick={() => void stopRun(chatId)}><Square /></IconButton>
        ) : (
          <IconButton label="Ask" tooltip="Ask (Enter)" size="icon-xs" disabled={!text.trim() || busy} onClick={() => void ask()}><ArrowUp /></IconButton>
        )}
      </div>
      <div className="flex items-baseline justify-between gap-2 text-2xs text-fg-subtle">
        <span>{INSTRUCTOR_READS}</span>
        {chatId && chat ? (
          <Button size="xs" variant="link" className="h-auto shrink-0 px-0 text-2xs" onClick={() => void openChat(chatId)}>Open chat</Button>
        ) : null}
      </div>
    </div>
  );
}
