import type { IconName } from '../components/ui/icons.ts';
import type { Tone } from '../components/ui/tones.ts';

interface Page {
  key: string;
  to: string;
  /** Its name (i18n), the same wherever the page is offered. */
  name: string;
  /** Its drawing; there is a filled one of each (`_fill`), for the page that is open. */
  icon: IconName;
  /** In a phone's tab bar, under this short name; the others have a tile on the first page. */
  tab?: string;
  tone?: Tone;
  /** Pages that belong to it: they light its place in the menu, and lead back to it. */
  parts?: readonly string[];
}

/**
 * Every page of the app, in its one order: the menu shows them all, the tab bar the ones with `tab`, the first page the
 * rest as tiles. A new page goes in here (or into the `parts` of the one it belongs to) and is reachable from everywhere.
 */
export const PAGES = [
  { key: 'home', to: '/dashboard', name: 'nav.home', icon: 'home', tab: 'nav.tabs.home' },
  { key: 'today', to: '/today', name: 'nav.today', icon: 'today', tab: 'nav.tabs.today', parts: ['/intake'] },
  { key: 'medications', to: '/medications', name: 'nav.medications', icon: 'medication', tab: 'nav.tabs.medications', parts: ['/schedule'] },
  { key: 'scan', to: '/scan', name: 'menu.scan', icon: 'photo_camera', tone: 'fine' },
  { key: 'emotion', to: '/emotion', name: 'menu.emotion', icon: 'sentiment_satisfied', tone: 'info' },
  { key: 'history', to: '/history', name: 'menu.history', icon: 'event_available', tone: 'fine' },
  { key: 'family', to: '/family', name: 'menu.family', icon: 'family_restroom', tone: 'info' },
  { key: 'chats', to: '/conversations', name: 'menu.chats', icon: 'forum', tone: 'fine' },
  { key: 'settings', to: '/settings', name: 'nav.settings', icon: 'settings', tab: 'nav.tabs.settings', parts: ['/privacy-settings'] },
] as const satisfies readonly Page[];

export type PageKey = typeof PAGES[number]['key'];

/** The page a path shows, or belongs to; undefined for one that stands alone (the set-up). */
export function pageOf(path: string) {
  return PAGES.find((page) => [page.to, ...('parts' in page ? page.parts : [])].some((own) => path === own || path.startsWith(`${own}/`)));
}
