import { useCallback, useEffect, useRef } from 'react';

/** The windows that stand open now, by the name in their entry of the browser's history. */
const open = new Set<string>();
const named = (): string | undefined => window.history.state?.window;

// An entry whose window is closed has nothing to show (the phone's forward key, the page loaded again): it is left again.
const leaveEmpty = () => { const name = named(); if (name && !open.has(name)) window.history.back(); };
window.addEventListener('popstate', leaveEmpty);
leaveEmpty();

/**
 * While `on`, the phone's back key closes a window instead of leaving the page. The window gets an entry of its own in the
 * browser's history: the address and the router's own state as they are, so the page under it notices nothing. Every other
 * way to close it goes through the answer, which takes that entry away again and then does what comes `after`; a page chosen
 * in the window replaces the entry. So the history never has a step too many or too few. `onClose` is called however the
 * window goes, also when the page under it changed: who opened it must not show it again.
 */
export function useBackKey(on: boolean, onClose: () => void): (after?: () => void) => void {
  const close = useRef(onClose);
  const going = useRef<{ after?: () => void } | null>(null);
  useEffect(() => { close.current = onClose; });

  useEffect(() => {
    if (!on) return;
    const name = Math.random().toString(36).slice(2);
    const state = window.history.state;
    open.add(name);
    window.history.pushState({ ...state, idx: (state?.idx ?? 0) + 1, window: name }, '');
    const left = () => {
      if (named() === name) return;
      const after = going.current?.after;
      close.current();
      // After the browser has brought the page back to where it was
      if (after) window.setTimeout(after, 50);
    };
    window.addEventListener('popstate', left);
    return () => {
      window.removeEventListener('popstate', left);
      open.delete(name);
      going.current = null;
      if (named() === name) window.history.back();   // taken away by the page, not closed by the person
      close.current();
    };
  }, [on]);

  return useCallback((after) => {
    if (!on) {
      close.current();
      after?.();
    } else if (!going.current) {
      going.current = { after };
      window.history.back();
    }
  }, [on]);
}
