import { useCallback, useEffect, useRef } from 'react';

/**
 * For answers that come late. Before a request: `const here = stillHere()`; after it, `here()` says whether the person
 * is still on the same visit to the same screen. If not, the answer may update what the page knows, but must not move
 * the page or speak about whoever is shown now. `screen` names what is shown.
 */
export function useStillHere(screen: string) {
  const visit = useRef<object | null>(null);
  useEffect(() => {
    visit.current = {};
    return () => { visit.current = null; };
  }, [screen]);
  return useCallback(() => {
    const started = visit.current;
    return () => started !== null && visit.current === started;
  }, []);
}
