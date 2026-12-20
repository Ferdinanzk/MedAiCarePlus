// useDoseList.ts: the doses of the day as the camera page may show them. It keeps the page's rule (pages/Intake.tsx, top):
// the list has one writer, `refresh`, and a dose that something may have changed is held back until it is known what became
// of it (`change`).
import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchWithin } from '../lib/api-deadline';
import { getFaceAuthHeaders } from '../lib/face-auth';
import { ApiError } from '../lib/reachy-api';
import type { DoseForm } from '../lib/scan';

export interface IntakeItem {
  id: number;
  med_id: number;
  name: string;
  dosage: string | null;
  scheduled_time: string | null;
  due_from?: string | null;
  expires_at?: string | null;
  status: 'pending' | 'missed' | 'taken' | 'skipped' | 'pending_confirmation';
  pills_remaining: number;
  warning: string | null;
  /** Not in the answer to Take Now (intake-now). */
  units_per_dose?: number;
  dose_form?: DoseForm;
  schedule_time?: unknown;
  taken_at?: string | null;
}

export type DoseStatus = IntakeItem['status'] | undefined;
export interface RecentEvent { event_id: string; intk_id: number; recorded_at: string }

/** A request of the camera page. It always ends (lib/api-deadline.ts): with its answer, with the server's refusal
 *  (ApiError), or with neither, and then nobody knows whether the server did it. */
export async function ask<T>(url: string, init: RequestInit = {}): Promise<T> {
  const { ok, status, body, unknown } = await fetchWithin(url, { ...init, headers: { ...getFaceAuthHeaders(), ...init.headers } });
  if (unknown || status === null) throw new Error('no answer');
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (!ok) throw new ApiError(status, typeof detail === 'string' ? detail : `Request failed (${status})`, body);
  return (body ?? {}) as T;
}

/** A request that may change a dose. */
export interface Change {
  /** Undefined when today's list does not have the dose (the last record was of another day). */
  id: number | undefined;
  /** Sends it, every time with the same body. */
  send: () => Promise<unknown>;
  /** The list shows that it was done. */
  saved: (status: DoseStatus) => boolean;
  /** What became of it: true when it was done, false when the server refused it, null when nobody knows; then once more after
   *  every "look again". */
  over?: (became: boolean | null, refusal: ApiError | null) => void;
}

export function useDoseList() {
  const [items, setItems] = useState<IntakeItem[]>([]);
  const [state, setState] = useState<'reading' | 'read' | 'failed'>('reading');
  const [recent, setRecent] = useState<RecentEvent | null>(null);
  const [recentUnread, setRecentUnread] = useState(false);
  // One entry for every change that is under way, so a dose with two of them waits for both.
  const [waiting, setWaiting] = useState<number[]>([]);
  // Nobody knows about these: the list could not be read after a change, or a change has no answer (`open`).
  const [unread, setUnread] = useState<number[]>([]);
  const [unanswered, setUnanswered] = useState<number[]>([]);
  const open = useRef<Change[]>([]);
  const latest = useRef<IntakeItem[]>([]);
  const running = useRef<Promise<boolean> | null>(null);
  const asked = useRef(false);
  const recentRead = useRef(0);

  const isDone = useCallback((one: Change) => one.saved(latest.current.find((item) => item.id === one.id)?.status), []);
  const keepOpen = useCallback((changes: Change[]) => {
    open.current = changes;
    setUnanswered(changes.flatMap(({ id }) => id ?? []));
  }, []);

  const readRecent = useCallback(async () => {
    const read = ++recentRead.current;
    const events = await ask<RecentEvent[]>('/api/intake/monitor/recent').catch(() => null);
    if (read !== recentRead.current) return;
    setRecent(events?.[0] ?? null);
    setRecentUnread(events === null);
  }, []);

  /** Reads the list, asked for after this moment: an answer that is still on its way is older than the newest change and is
   *  thrown away, also the one about the last record. True when it could be read. */
  const refresh = useCallback((): Promise<boolean> => {
    asked.current = true;
    recentRead.current += 1;
    running.current ??= (async () => {
      let read = false;
      while (asked.current) {
        asked.current = false;
        const rows = await ask<IntakeItem[]>('/api/medications/today').catch(() => null);
        if (asked.current) continue;
        read = Array.isArray(rows);
        setState(read ? 'read' : 'failed');
        if (!read) continue;
        latest.current = rows!;
        setItems(rows!);
        setUnread([]);
        keepOpen(open.current.filter((one) => !isDone(one)));
        void readRecent();
      }
      running.current = null;
      return read;
    })();
    return running.current;
  }, [isDone, keepOpen, readRecent]);

  useEffect(() => { void refresh(); }, [refresh]);

  /** Holds a dose back until the list was read; unknown when it could not be. Gives the end of the hold. */
  const hold = useCallback((id: number | undefined) => {
    if (id === undefined) return () => {};
    setWaiting((current) => [...current, id]);
    return (read: boolean) => {
      setWaiting((current) => current.filter((_, index) => index !== current.indexOf(id)));
      if (!read) setUnread((current) => [...new Set([...current, id])]);
    };
  }, []);

  /** Something on the page says that this dose has just changed. */
  const settle = useCallback(async (id: number | undefined) => {
    const letGo = hold(id);
    letGo(await refresh());
  }, [hold, refresh]);

  /** Every request that may change a dose goes through here, and the dose is let go only with a proof.
   *
   *  A request without an answer may still be done later, so a list that shows the dose as it was proves nothing. The same
   *  request is sent once more, and its answer is the proof: on the server it waits for the first one and is counted once.
   *  - recorded by hand, skipped: both lock the row of the dose (transition_intake); the second finds it done, `changed: false`
   *  - taken back: both lock the record (undo_monitored); `already_corrected`
   *  - the answer to the camera, the end of a session: one after the other behind the lock of the session; the second gets 409
   *  Only "done" and 409 come from behind these locks: any other refusal of the second one says nothing about the first.
   *  Guards: tests/test_dose_requests_db.py on the server, `again` in tests/intake-page.spec.ts.
   *
   *  Without that answer the dose stays unknown, and "look again" does the same once more. */
  const follow = useCallback(async (one: Change, first: boolean) => {
    const letGo = hold(one.id);
    let refusal = null as ApiError | null;
    const answers = (again: boolean) => one.send().then(() => true, (problem) => {
      const refused = problem instanceof ApiError && (!again || problem.status === 409);
      if (refused) refusal = problem;
      return refused;
    });
    let answered = first && await answers(false);
    let read = await refresh();
    if (!answered && read && !isDone(one)) {
      answered = await answers(true);
      read = await refresh();
    }
    const became = answered && !refusal || read && isDone(one) ? true : answered && read ? false : null;
    const others = open.current.filter((other) => other !== one);
    keepOpen(!answered && became === null && one.id !== undefined ? [...others, one] : others);
    letGo(read);
    one.over?.(became, refusal);
  }, [hold, isDone, keepOpen, refresh]);

  return {
    items, state, recent, recentUnread, refresh, settle,
    change: useCallback((one: Change) => void follow(one, true), [follow]),
    isWaiting: (id: number) => waiting.includes(id),
    isUnknown: (id: number) => unread.includes(id) || unanswered.includes(id),
    /** "Look again": the list, and every change that has no answer yet. */
    look: () => {
      if (state === 'failed') setState('reading');
      if (open.current.length === 0) void refresh();
      for (const one of open.current) void follow(one, false);
    },
  };
}
