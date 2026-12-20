import { useCallback, useRef, useState } from 'react';

/** What became of one press: it worked · it failed · it failed, but the same thing was pressed again since or is done
 *  already, so nothing is said about it. */
export type Answer = 'done' | 'failed' | 'overtaken';

/** Counts the presses for each thing, and says what a press's answer is worth when it comes. */
export function countPresses() {
  const newest = new Map<string, number>();
  return (thing: string) => {
    const press = (newest.get(thing) ?? 0) + 1;
    newest.set(thing, press);
    return (worked: boolean): Answer => {
      const now = newest.get(thing)!;
      if (worked) newest.set(thing, now + 1);   // done: no other press for it can fail any more
      return worked ? 'done' : now === press ? 'failed' : 'overtaken';
    };
  };
}

/** One time that the window stands open, and what it asks about. */
export interface Visit { thing: string }

/** What an answer does to the window: `mine` is the one it was pressed in, `open` the one that stands open now. What is
 *  done is done for every window that asks about the same thing, also one opened again since; a failure is said only in
 *  the window it was pressed in. */
export function windowAfter(answer: Answer, mine: Visit, open: Visit | null, close = false): 'leave' | 'failed' | null {
  if (answer === 'done') return open?.thing === mine.thing ? 'leave' : null;
  if (answer === 'overtaken' || open !== mine) return null;
  return close ? 'leave' : 'failed';
}

export interface Question<T> {
  /** What the window asks about; null: no window. */
  about: T | null;
  busy: boolean;
  failed: boolean;
  ask: (thing: T) => void;
  leave: () => void;
  /** Sends the "yes" for the thing the window asks about; `send` answers whether it worked. The window goes when it did,
   *  with `close` also when it did not (the page then says so). */
  send: (send: () => Promise<boolean>, close?: boolean) => Promise<Answer>;
}

/** The question of a ConfirmWindow and its answer, one for every page. The window can be left or pressed again when no
 *  answer comes, so an answer may find another thing in it, or a newer press: `countPresses` and `windowAfter` say what it
 *  is still worth. A page reads its own data again after 'done', whichever press it was. `keyOf` names a thing that is not a
 *  text or a number. */
export function useQuestion<T>(keyOf: (thing: T) => string = String): Question<T> {
  const [about, setAbout] = useState<T | null>(null);
  const [state, setState] = useState<'busy' | 'failed' | null>(null);
  const visit = useRef<Visit | null>(null);
  const [pressed] = useState(countPresses);

  const leave = useCallback(() => {
    visit.current = null;
    setAbout(null);
    setState(null);
  }, []);
  const ask = (thing: T) => {
    visit.current = { thing: keyOf(thing) };
    setAbout(thing);
    setState(null);
  };
  const send = async (request: () => Promise<boolean>, close = false) => {
    const mine = visit.current!;
    const answered = pressed(mine.thing);
    setState('busy');
    const answer = answered(await request().catch(() => false));
    const next = windowAfter(answer, mine, visit.current, close);
    if (next === 'leave') leave();
    if (next === 'failed') setState('failed');
    return answer;
  };
  return { about, busy: state === 'busy', failed: state === 'failed', ask, leave, send };
}
