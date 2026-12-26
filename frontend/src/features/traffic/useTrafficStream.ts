import { useEffect, useRef, useState } from 'react';
import * as api from '@/api/client';

export type FlowRates = Record<string, { fwd?: number; rev?: number }>;

export interface TrafficStream {
  run: api.TrafficRun | null;
  /** Per-flow samples (runs of up to 16 flows; bigger runs send totals only). */
  flows: api.FlowSample[];
  /** All flows together, once per interval. */
  totals: api.TrafficTotals[];
  /** Each flow's latest rate (the busiest 200), from the live status. */
  rates: FlowRates;
  /** Everyday traffic: how each sender and receiver is doing. */
  everyday: api.EverydayPair[];
  elapsed: number | null;
  ended: boolean;
  connection: 'connecting' | 'open' | 'closed';
}

type Message =
  | { type: 'hello'; run: api.TrafficRun; backlog: { flows: api.FlowSample[]; totals: api.TrafficTotals[] } }
  | { type: 'flow'; samples: api.FlowSample[] }
  | { type: 'status'; elapsed: number; total: api.TrafficTotals; flows: FlowRates; everyday?: api.EverydayPair[] }
  | { type: 'end'; result: Record<string, unknown> | null };

const TICK_MS = 1000;
const flowKey = (s: api.FlowSample) => `${s.flow_id}:${s.direction}:${s.side}:${s.t}`;
const totalKey = (s: api.TrafficTotals) => String(s.t);

function merge<T>(into: T[], seen: Set<string>, items: readonly T[], key: (x: T) => string): boolean {
  let added = false;
  for (const it of items) {
    const k = key(it);
    if (seen.has(k)) continue;
    seen.add(k);
    into.push(it);
    added = true;
  }
  return added;
}

/** A traffic run's samples and totals, live over its WebSocket (backlog first,
 *  then updates), re-rendered once a second. Works for finished runs too. */
export function useTrafficStream(topologyId: string | null, jobId: string): TrafficStream {
  const [state, setState] = useState<TrafficStream>({ run: null, flows: [], totals: [], rates: {}, everyday: [], elapsed: null, ended: false, connection: 'connecting' });
  const buf = useRef({ flows: [] as api.FlowSample[], totals: [] as api.TrafficTotals[], fseen: new Set<string>(), tseen: new Set<string>(), dirty: false });

  useEffect(() => {
    if (!topologyId) return;
    let closed = false;
    let ended = false;
    let ws: WebSocket | null = null;
    let retry: ReturnType<typeof setTimeout> | null = null;
    const b = buf.current;
    b.flows = [];
    b.totals = [];
    b.fseen = new Set();
    b.tseen = new Set();

    const flush = () => {
      if (!b.dirty) return;
      b.dirty = false;
      setState((s) => ({ ...s, flows: b.flows.slice(), totals: b.totals.slice() }));
    };
    const tick = setInterval(flush, TICK_MS);

    const connect = () => {
      setState((s) => ({ ...s, connection: 'connecting' }));
      ws = new WebSocket(api.wsUrl(api.trafficWsPath(topologyId, jobId)));
      ws.onopen = () => setState((s) => ({ ...s, connection: 'open' }));
      ws.onmessage = (ev: MessageEvent<string>) => {
        let msg: Message;
        try { msg = JSON.parse(ev.data) as Message; } catch { return; }
        switch (msg.type) {
          case 'hello':
            b.dirty = merge(b.flows, b.fseen, msg.backlog.flows, flowKey) || b.dirty;
            b.dirty = merge(b.totals, b.tseen, msg.backlog.totals ?? [], totalKey) || b.dirty;
            setState((s) => ({ ...s, run: msg.run, everyday: msg.run.everyday_pairs ?? [] }));
            flush();
            break;
          case 'flow':
            b.dirty = merge(b.flows, b.fseen, msg.samples, flowKey) || b.dirty;
            break;
          case 'status':
            b.dirty = merge(b.totals, b.tseen, [msg.total], totalKey) || b.dirty;
            setState((s) => ({ ...s, elapsed: msg.elapsed, rates: msg.flows, everyday: msg.everyday ?? s.everyday }));
            break;
          case 'end':
            ended = true;
            flush();
            void api.getTrafficRun(jobId).then((run) => setState((s) => ({ ...s, run, everyday: run.everyday_pairs ?? s.everyday, ended: true })), () => setState((s) => ({ ...s, ended: true })));
            break;
        }
      };
      ws.onclose = () => {
        setState((s) => ({ ...s, connection: 'closed' }));
        if (!closed && !ended) retry = setTimeout(connect, 2000);
      };
    };
    connect();
    return () => {
      closed = true;
      clearInterval(tick);
      if (retry) clearTimeout(retry);
      ws?.close();
    };
  }, [topologyId, jobId]);

  return state;
}
