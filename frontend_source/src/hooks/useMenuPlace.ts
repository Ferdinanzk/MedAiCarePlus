import { useSyncExternalStore } from 'react';

/** Where the menu of this screen is: a `column` with every page beside a page of 900 px, a narrow `rail` with five (a tablet
 *  lying, Kebbi's screen), or the phone's tab `bar`. */
export type MenuPlace = 'bar' | 'rail' | 'column';

/** The one place that decides it, by the width alone: the keyboard takes of the height, and the frame must not change while
 *  somebody types. In rem: a reader whose browser sets all text larger gets the phone's way sooner. The rail begins where
 *  the pages get two columns (lg:). */
const COLUMN = '(min-width: 72.25rem)', RAIL = '(min-width: 64rem)';

const subscribe = (changed: () => void) => {
  const queries = [COLUMN, RAIL].map((width) => window.matchMedia(width));
  queries.forEach((query) => query.addEventListener('change', changed));
  return () => queries.forEach((query) => query.removeEventListener('change', changed));
};
const place = (): MenuPlace => (window.matchMedia(COLUMN).matches ? 'column' : window.matchMedia(RAIL).matches ? 'rail' : 'bar');

export const useMenuPlace = () => useSyncExternalStore(subscribe, place);
