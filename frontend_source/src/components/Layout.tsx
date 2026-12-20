import { useLayoutEffect } from 'react';
import { Outlet, useLocation, useNavigationType } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import { useIsMenuAway } from '../hooks/useMenuAway';
import Frame, { type Bar } from './ui/Frame';
import LinePausedBanner from './LinePausedBanner';
import FaceAgainBanner from './FaceAgainBanner';

/** What the frame of each page holds: the menu on all of them; at the top the app's name on the four pages of every day, on
 *  the others the way back to the first page, and beside it the page it belongs to. The set-up has no menu: on the first
 *  visit its own buttons are the only way out, and when the face is taken again a wrong tap would stop the camera. */
function useBar(pathname: string, search: string): Bar {
  const { t } = useTranslation();
  const back = { to: '/dashboard', label: t('nav.home'), name: t('menu.home') };
  const today = { to: '/today', label: t('nav.today') };
  const medications = { to: '/medications', label: t('nav.medications') };
  const settings = { to: '/settings', label: t('nav.settings') };
  switch (pathname) {
    case '/dashboard': case '/today': case '/medications': case '/settings': return { menu: true };
    // A step inside the page (a person, a code, the camera) leads back to the page itself
    case '/emotion': return search.includes('view=') ? { back: { to: '/emotion', label: t('emotion.title'), step: true }, menu: true } : { back, menu: true };
    case '/family': return /step=(?!done)|person=/.test(search) ? { back: { to: '/family', label: t(search.includes('step=') ? 'common.back' : 'family.title'), step: true }, menu: true } : { back, menu: true };
    case '/history': return { back, aside: today, menu: true };
    case '/schedule': return { back, aside: medications, menu: true };
    case '/privacy-settings': return { back, aside: settings, menu: true };
    case '/onboarding': return search.includes('face=') ? { back } : {};
    default: return pathname.startsWith('/settings/') ? { back, aside: settings, menu: true } : { back, menu: true };
  }
}

/** The frame of every page behind the login, and what is said on all of them: above the page, on a low screen below it,
 *  where the height belongs to the page's own buttons. Not while a camera is open: a tap on it would end the recording. The
 *  first page has a place of its own for each. */
export default function Layout() {
  const { pathname, search } = useLocation();
  const how = useNavigationType();
  const away = useIsMenuAway();
  // The menu stands on every page, also far down a long one: another page is read from its top. Going back, the browser
  // returns to the place itself.
  useLayoutEffect(() => {
    if (how !== 'POP') window.scrollTo({ top: 0, behavior: 'instant' });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pathname]);
  const home = pathname === '/dashboard';
  return (
    <Frame {...useBar(pathname, search)}>
      <div className="flex flex-col">
        {!home && (
          <div className={`flex-col gap-gutter-sm pb-gutter-md empty:hidden low:order-last low:pb-0 low:pt-gutter-lg ${away ? 'hidden' : 'flex'}`}>
            <LinePausedBanner />
            {pathname !== '/onboarding' && <FaceAgainBanner />}
          </div>
        )}
        <div className="min-w-0"><Outlet /></div>
      </div>
    </Frame>
  );
}
