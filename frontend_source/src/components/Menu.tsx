import { useState, type MouseEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, useLocation } from 'react-router-dom';
import { useBarHeight } from '../hooks/useBarHeight';
import { faceLogout } from '../lib/face-auth';
import { PAGES, pageOf } from '../lib/pages';
import LanguageSwitcher from './LanguageSwitcher';
import TalkCard from './TalkCard';
import Brand from './ui/Brand';
import { ConfirmWindow, Sheet } from './ui/Dialog';
import Icon from './ui/Icon';

const logout = () => {
  faceLogout();
  localStorage.removeItem('onboarding_complete');
  localStorage.removeItem('onboarding_family_done');
  window.location.href = '/login';
};

/** Log out, asked first: in a menu that is always at hand a finger lands on it by mistake. */
export function LogoutWindow({ onNo }: { onNo: () => void }) {
  const { t } = useTranslation();
  return (
    <ConfirmWindow title={t('nav.logoutAsk')} yes={t('common.logout')} no={t('nav.logoutNo')} onYes={logout} onNo={onNo}>
      <p>{t('nav.logoutHelp')}</p>
    </ConfirmWindow>
  );
}

type Close = (after?: () => void) => void;

/** The way to a page, from a tab, the column or (with `close`) the sheet. On the page itself it leads to its top, and what
 *  the page keeps in the history (a medicine being checked) stays; a step inside a page has its place in the address, and
 *  from there it leads to the page like any other way. */
function PageLink({ to, close, className, children }: { to: string; close?: Close; className: string; children: ReactNode }) {
  const { pathname, search } = useLocation();
  const here = pathname === to;
  const stay = (event: MouseEvent) => {
    if (!here || search || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    const toTop = () => window.scrollTo({ top: 0 });
    if (close) close(toTop);
    else toTop();
  };
  return (
    <Link to={to} replace={close !== undefined} onClick={stay} aria-current={here ? 'page' : pageOf(pathname)?.to === to ? 'true' : undefined} className={className}>
      {children}
    </Link>
  );
}

const ROW = 'flex w-full min-w-0 items-center rounded-md text-left font-label transition-colors duration-100 ';
const SIZE = {
  /** In the column of a wide screen. */
  column: `${ROW}min-h-[48px] gap-gutter-md px-gutter-md py-gutter-xs text-label-md`,
  /** In the sheet, under a thumb. */
  sheet: `${ROW}min-h-[56px] gap-gutter-md px-gutter-md py-gutter-sm text-label-lg`,
};
const QUIET = 'text-on-surface-variant hover:bg-surface-container-low active:bg-surface-container';

/** Every page with its drawing and its name, the open one filled; log out at the end. In the sheet two beside each other
 *  from 640 px on: on Kebbi's screen all of them are in sight, with log out. */
function Pages({ size, close, onLogout, between }: { size: keyof typeof SIZE; close?: Close; onLogout: () => void; between?: ReactNode }) {
  const { t } = useTranslation();
  const { pathname } = useLocation();
  const open = pageOf(pathname);
  return (
    <>
      <nav aria-label={t('nav.title')}>
        <ul className={size === 'sheet' ? 'sm:grid sm:grid-cols-2' : ''}>
          {PAGES.map(({ key, to, name, icon }) => {
            const here = open?.key === key;
            return (
              <li key={key}>
                <PageLink to={to} close={close} className={`${SIZE[size]} ${here ? 'bg-surface-variant/70 text-primary' : QUIET}`}>
                  <Icon name={here ? `${icon}_fill` : icon} className="text-title-lg" />
                  <span className="min-w-0 [overflow-wrap:anywhere]">{t(name)}</span>
                </PageLink>
              </li>
            );
          })}
        </ul>
      </nav>
      {between}
      <button type="button" onClick={onLogout} className={`${SIZE[size]} ${QUIET}`}>
        <Icon name="logout" className="text-title-lg" /><span className="min-w-0">{t('common.logout')}</span>
      </button>
    </>
  );
}

/** Pages with 小慈's own button, with its state beside it: it is not on the screen twice. */
const HAVE_TALK = ['/dashboard', '/settings/robot'];

/** The menu of a wide screen: always in sight on the left. */
export function MenuColumn() {
  const { pathname } = useLocation();
  const [leaving, setLeaving] = useState(false);
  return (
    <>
      <div className="sticky top-0 flex h-screen w-[256px] shrink-0 flex-col overflow-y-auto border-r border-outline-variant/40 bg-surface-container-lowest px-gutter-sm pb-gutter-sm">
        <div className="flex min-h-[80px] shrink-0 items-center px-gutter-sm"><Brand /></div>
        <Pages size="column" onLogout={() => setLeaving(true)}
          between={<div className="mt-auto py-gutter-sm">{!HAVE_TALK.includes(pathname) && <TalkCard small />}</div>} />
      </div>
      {/* Not inside the column, which stays under the top bar: the window covers both */}
      {leaving && <LogoutWindow onNo={() => setLeaving(false)} />}
    </>
  );
}

/** The way to all nine pages from the fifth place of the tab bar or the rail, and the question behind its 登出. `windows`
 *  stands beside the bar, not inside it: a sticky or fixed one would keep them under the page. */
function useAllPages() {
  const { t } = useTranslation();
  const { key: entry } = useLocation();
  // Open over one place of the app only: another page or step under it closes it, and the sheet then says so (onClose), or
  // coming back to that place would open it again. Never cleared while drawing: the router may throw that drawing away.
  const [openOn, setOpenOn] = useState<string | null>(null);
  const [leaving, setLeaving] = useState(false);
  const open = openOn === entry;
  const windows = (
    <>
      {open && (
        <Sheet title={t('menu.title')} onClose={() => setOpenOn(null)}>
          {(close) => <Pages size="sheet" close={close} onLogout={() => close(() => setLeaving(true))} />}
        </Sheet>
      )}
      {leaving && <LogoutWindow onNo={() => setLeaving(false)} />}
    </>
  );
  return { open, show: () => setOpenOn(entry), windows };
}

/** The four pages of every day and the way to all the others, each a drawing above its word: in the tab bar and in the
 *  rail. `place` is how one of them stands there, with the size of its words. */
function Five({ list, place, open, onAll }: { list: string; place: string; open: boolean; onAll: () => void }) {
  const { t } = useTranslation();
  const { pathname } = useLocation();
  const here = pageOf(pathname);
  const one = (on: boolean) => `flex w-full min-w-0 flex-col items-center rounded-md text-center font-label font-semibold leading-tight tracking-[0.2px] ${place} ${
    on ? 'bg-surface-variant/70 text-primary' : 'text-on-surface-variant hover:bg-surface-container-low'}`;
  return (
    <ul className={list}>
      {PAGES.flatMap((page) => ('tab' in page ? [page] : [])).map(({ key, to, icon, tab: name }) => (
        <li key={key} className="flex min-w-0">
          <PageLink to={to} className={one(here?.key === key)}>
            <Icon name={here?.key === key ? `${icon}_fill` : `${icon}_thin`} className="mb-0.5 text-[1.25em]" />
            <span className="max-w-full">{t(name)}</span>
          </PageLink>
        </li>
      ))}
      <li className="flex min-w-0">
        <button type="button" onClick={onAll} aria-haspopup="dialog" aria-expanded={open} className={one(open)}>
          <Icon name={open ? 'menu_fill' : 'menu_thin'} className="mb-0.5 text-[1.25em]" />
          <span className="max-w-full">{t('nav.tabs.menu')}</span>
        </button>
      </li>
    </ul>
  );
}

/** The menu of a phone: at the bottom, where the thumb is. How high it is stands in --tabbar, for everything else that
 *  keeps to the bottom of the screen (FormEnd, index.css). */
export function TabBar() {
  const { t, i18n } = useTranslation();
  const bar = useBarHeight<HTMLElement>('--tabbar');
  const { open, show, windows } = useAllPages();
  // Five always fit side by side. Set larger, the Chinese names break in two in their middle (they carry the place) and go
  // on growing; an English word cannot break, so it stops where five still fit.
  const words = i18n.language.startsWith('zh') ? 'text-[min(1rem,7vw)] [word-break:keep-all]' : 'text-[min(1rem,4.2vw)]';
  return (
    <>
      <nav ref={bar} aria-label={t('nav.title')} className="safe-area-bottom fixed inset-x-0 bottom-0 z-40 border-t border-outline-variant/60 bg-surface-container-lowest shadow-lg">
        <Five list="mx-auto grid max-w-[560px] grid-cols-5 gap-x-[2px] px-gutter-xs py-gutter-xs" place={`min-h-[56px] pb-gutter-xs pt-[7px] ${words}`}
          open={open} onAll={show} />
      </nav>
      {windows}
    </>
  );
}

/** The menu of a tablet lying and of Kebbi's screen, 540 px high: the same five on the left, so the page needs no bar above
 *  or below it. On top of it the app's sign, or the way back (`back`) of a step inside a page; the five never move. It keeps
 *  16 px from the top: Kebbi's own button there closes the whole app. While a page has taken the menu away only the five go,
 *  so the page stays in its place. 96 px and not more: the cards beside it just fit. In a lower window it scrolls. */
export function MenuRail({ back, away }: { back?: ReactNode; away: boolean }) {
  const { t, i18n } = useTranslation();
  const { open, show, windows } = useAllPages();
  // Set larger, the words stop growing where all five still stand on Kebbi's screen
  const words = i18n.language.startsWith('zh') ? 'text-[min(1.125rem,24px)] [word-break:keep-all]' : 'text-[min(1.125rem,20px)]';
  return (
    <>
      <div className="sticky top-0 flex h-screen w-[96px] shrink-0 flex-col gap-gutter-sm overflow-y-auto border-r border-outline-variant/40 bg-surface-container-lowest px-gutter-xs pb-gutter-sm pt-gutter-md [scrollbar-width:thin]">
        <div className="flex h-[56px] shrink-0 items-center justify-center">{back || <Brand small />}</div>
        {!away && (
          <nav aria-label={t('nav.title')} className="shrink-0">
            <Five list="flex flex-col gap-gutter-sm" place={`min-h-[64px] justify-center py-gutter-xs ${words}`} open={open} onAll={show} />
          </nav>
        )}
        <div className="mt-auto shrink-0"><LanguageSwitcher over /></div>
      </div>
      {windows}
    </>
  );
}
