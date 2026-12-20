import { useLayoutEffect, useSyncExternalStore } from 'react';

let holders = 0;
const listeners = new Set<() => void>();
const change = (by: number) => {
  holders += by;
  listeners.forEach((listener) => listener());
};
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
};

/** A page takes the menu away while `away`: one wrong tap would end something that cannot be picked up again, such as the
 *  camera watching a dose. The way back in the top bar stays. */
export function useMenuAway(away: boolean): void {
  useLayoutEffect(() => {
    if (!away) return;
    change(1);
    return () => change(-1);
  }, [away]);
}

/** For the frame: whether a page has taken it away now. */
export const useIsMenuAway = () => useSyncExternalStore(subscribe, () => holders > 0);
