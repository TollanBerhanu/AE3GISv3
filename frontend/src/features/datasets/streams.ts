// A recording's and a build's live channels (WebSocket), with reconnects.
import { useEffect, useState } from 'react';
import * as api from '@/api/client';

export interface BlockLive { status: string; started_at: number | null; ended_at: number | null }
/** One capture group while it records: its capture points (listening /
 *  failed), packets, kernel drops, bytes on disk and the rate. */
export interface GroupLive { points: number; ready: number; failed: number; packets: number; dropped: number; bytes: number; rate_bps?: number }

export interface RecordingStream {
  recording: api.DatasetRecording | null;
  phase: string | null;
  elapsed: number;
  t0: number | null;
  activityStart: number | null;
  groups: Record<string, GroupLive>;
  /** Free space on the server's data volume (bytes), while recording. */
  diskFree: number | null;
  blocks: Record<string, BlockLive>;
  /** Each block's latest output (a tail). */
  output: Record<string, string>;
  ended: boolean;
  connection: 'connecting' | 'open' | 'closed';
}

interface LiveState {
  phase?: string;
  elapsed?: number;
  t0?: number | null;
  activity_start?: number | null;
  groups?: Record<string, GroupLive>;
  disk_free?: number | null;
  blocks?: Record<string, BlockLive>;
}

type RecordingMessage =
  | { type: 'hello'; recording: api.DatasetRecording }
  | { type: 'phase'; phase: string }
  | { type: 'status'; elapsed: number; groups: Record<string, GroupLive>; disk_free?: number | null }
  | ({ type: 'block'; block: string } & BlockLive)
  | { type: 'output'; block: string; proc: string; text: string }
  | { type: 'end'; result: Record<string, unknown> | null };

const OUTPUT_KEEP = 2000;

function follow<M>(path: string, onMessage: (msg: M) => boolean | void, onConnection: (c: 'connecting' | 'open' | 'closed') => void): () => void {
  let closed = false;
  let ended = false;
  let ws: WebSocket | null = null;
  let retry: ReturnType<typeof setTimeout> | null = null;
  const connect = () => {
    onConnection('connecting');
    ws = new WebSocket(api.wsUrl(path));
    ws.onopen = () => onConnection('open');
    ws.onmessage = (ev: MessageEvent<string>) => {
      let msg: M;
      try { msg = JSON.parse(ev.data) as M; } catch { return; }
      if (onMessage(msg) === true) ended = true;
    };
    ws.onclose = () => {
      onConnection('closed');
      if (!closed && !ended) retry = setTimeout(connect, 2000);
    };
  };
  connect();
  return () => {
    closed = true;
    if (retry) clearTimeout(retry);
    ws?.close();
  };
}

/** A recording, live: its phase, per-group capture totals, block states and
 *  output; once it ends, the recording as stored (result, builds). */
export function useRecordingStream(topologyId: string | null, jobId: string): RecordingStream {
  const [state, setState] = useState<RecordingStream>({
    recording: null, phase: null, elapsed: 0, t0: null, activityStart: null, groups: {}, diskFree: null, blocks: {}, output: {}, ended: false, connection: 'connecting',
  });

  useEffect(() => {
    if (!topologyId) return;
    return follow<RecordingMessage>(
      api.datasetWsPath(topologyId, jobId),
      (msg) => {
        switch (msg.type) {
          case 'hello': {
            const live = (msg.recording.live_state ?? null) as LiveState | null;
            setState((s) => ({
              ...s,
              recording: msg.recording,
              phase: live?.phase ?? s.phase,
              elapsed: live?.elapsed ?? s.elapsed,
              t0: live?.t0 ?? s.t0,
              activityStart: live?.activity_start ?? s.activityStart,
              groups: live?.groups ?? s.groups,
              diskFree: live?.disk_free ?? s.diskFree,
              blocks: live?.blocks ?? s.blocks,
              ended: !msg.recording.live,
            }));
            return !msg.recording.live && msg.recording.status !== 'queued';
          }
          case 'phase':
            setState((s) => ({ ...s, phase: msg.phase, activityStart: msg.phase === 'recording' && !s.activityStart ? Date.now() / 1000 : s.activityStart }));
            return;
          case 'status':
            setState((s) => ({ ...s, elapsed: msg.elapsed, groups: msg.groups ?? s.groups, diskFree: msg.disk_free ?? s.diskFree }));
            return;
          case 'block': {
            const { block, status, started_at, ended_at } = msg;
            setState((s) => ({ ...s, blocks: { ...s.blocks, [block]: { status, started_at, ended_at } } }));
            return;
          }
          case 'output':
            setState((s) => ({ ...s, output: { ...s.output, [msg.block]: ((s.output[msg.block] ?? '') + msg.text).slice(-OUTPUT_KEEP) } }));
            return;
          case 'end':
            void api.getRecording(jobId).then(
              (recording) => setState((s) => ({ ...s, recording, ended: true })),
              () => setState((s) => ({ ...s, ended: true })),
            );
            return true;
        }
      },
      (connection) => setState((s) => ({ ...s, connection })),
    );
  }, [topologyId, jobId]);

  return state;
}

export interface BuildStream {
  build: api.DatasetBuild | null;
  message: string | null;
  ended: boolean;
}

type BuildMessage =
  | { type: 'hello'; build: api.DatasetBuild }
  | { type: 'progress'; message?: string }
  | { type: 'end'; result: Record<string, unknown> | null };

/** A build, live: its progress line, then the build as stored (files, counts). */
const NO_BUILD: BuildStream = { build: null, message: null, ended: false };

export function useBuildStream(topologyId: string | null, buildId: string | null): BuildStream {
  // Keyed by build: switching builds shows nothing stale while the next connects.
  const [state, setState] = useState<BuildStream & { key: string | null }>({ ...NO_BUILD, key: null });

  useEffect(() => {
    if (!topologyId || !buildId) return;
    const setState2 = (fn: (s: BuildStream) => BuildStream) =>
      setState((s) => ({ ...fn(s.key === buildId ? s : NO_BUILD), key: buildId }));
    return follow<BuildMessage>(
      api.datasetWsPath(topologyId, buildId),
      (msg) => {
        switch (msg.type) {
          case 'hello':
            setState2((s) => ({ ...s, build: msg.build, ended: !msg.build.live }));
            return !msg.build.live && msg.build.status !== 'queued';
          case 'progress':
            setState2((s) => ({ ...s, message: msg.message ?? s.message }));
            return;
          case 'end':
            void api.getBuild(buildId).then(
              (build) => setState2((s) => ({ ...s, build, ended: true })),
              () => setState2((s) => ({ ...s, ended: true })),
            );
            return true;
        }
      },
      () => {},
    );
  }, [topologyId, buildId]);

  return state.key === buildId && buildId ? state : NO_BUILD;
}
