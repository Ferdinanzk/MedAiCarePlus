import type { MouseEvent, ReactNode } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { useBarHeight } from '../../hooks/useBarHeight';
import { useIsMenuAway } from '../../hooks/useMenuAway';
import { useMenuPlace } from '../../hooks/useMenuPlace';
import LanguageSwitcher from '../LanguageSwitcher';
import { MenuColumn, MenuRail, TabBar } from '../Menu';
import Brand from './Brand';
import Button from './Button';

export interface Bar {
  /** The way back, always at the same place; without it the app's name stands there. `step`: the page before was another
   *  part of the same task, so it goes back like the phone's own back key; `to` is for a page opened by its address. */
  back?: { to: string; label: string; name?: string; step?: boolean };
  /** A second way beside it: the page this one belongs to. */
  aside?: { to: string; label: string };
  /** The way to all the other pages: where it stands says useMenuPlace. Not where a wrong tap would end something (the
   *  set-up, the consent). */
  menu?: boolean;
}

/** The top of a page that has no rail. How high it is stands in --topbar: what is brought into view stands below it
 *  (index.css). */
function TopBar({ children }: { children: ReactNode }) {
  const bar = useBarHeight<HTMLElement>('--topbar');
  return (
    <header ref={bar} className="safe-area-top sticky top-0 z-40 border-b border-outline-variant/40 bg-surface">
      <div className="mx-auto flex w-full max-w-5xl flex-wrap items-center justify-between gap-gutter-sm px-page-margin py-gutter-md low:py-gutter-xs">
        {children}
        <LanguageSwitcher />
      </div>
    </header>
  );
}

/** Every page of the app stands in this frame: the top bar, the menu, and the page between them; with the rail there is no
 *  bar above or below the page. Which page has what: Layout.tsx. Pages outside of it (signing in, the legal texts) use it
 *  themselves. */
export default function Frame({ back, aside, menu = false, children }: Bar & { children: ReactNode }) {
  const navigate = useNavigate();
  const place = useMenuPlace();
  const away = useIsMenuAway();
  const column = menu && place === 'column' && !away;
  const rail = menu && place === 'rail';
  const stepBack = (event: MouseEvent) => {
    if (!back?.step || !(window.history.state?.idx > 0)) return;
    event.preventDefault();
    navigate(-1);
  };
  const wayBack = (look: 'back' | 'backOver') => back && (
    <Button look={look} to={back.to} onClick={stepBack} aria-label={back.name} icon="arrow_back">{back.label}</Button>
  );
  return (
    <div className="flex min-h-screen bg-surface">
      {column && <MenuColumn />}
      {/* Its first entry is the first page: the way back there is only needed while the five are away */}
      {rail && <MenuRail back={(back?.step || away) && wayBack('backOver')} away={away} />}
      {/* Always in this place, with or without a menu: the page must not start again when that changes */}
      <div className="min-w-0 flex-1">
        {!rail && (
          <TopBar>
            {back ? (
              <div className="flex min-w-0 flex-wrap items-center gap-gutter-xs">
                {wayBack('back')}
                {aside && (
                  <Link to={aside.to} className="inline-flex min-h-[48px] items-center px-gutter-md font-label text-label-md text-on-surface-variant underline underline-offset-4">
                    {aside.label}
                  </Link>
                )}
              </div>
            ) : column ? <span /> : <Brand />}
          </TopBar>
        )}
        <main className="mx-auto w-full max-w-5xl px-page-margin pb-[calc(var(--tabbar,0px)+32px)] pt-gutter-md">{children}</main>
      </div>
      {menu && place === 'bar' && !away && <TabBar />}
    </div>
  );
}
