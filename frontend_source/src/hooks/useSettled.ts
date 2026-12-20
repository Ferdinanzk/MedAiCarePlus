import { useEffect, useState } from 'react';

const SETTLE_MS = 500;
/** Where the second tap would record a dose or take one back. */
export const DOSE_SETTLE_MS = 700;

/**
 * False for the first half second (`ms`) after `key` changes: a shaking hand taps twice, and the second tap must never answer
 * the next question or the next medicine, which has just come up under the same finger.
 */
export function useSettled(key: string, ms = SETTLE_MS): boolean {
  const [settled, setSettled] = useState<string | null>(null);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(key), ms);
    return () => window.clearTimeout(timer);
  }, [key, ms]);
  return settled === key;
}
