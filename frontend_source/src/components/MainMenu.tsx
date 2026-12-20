import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMenuPlace } from '../hooks/useMenuPlace';
import { PAGES } from '../lib/pages';
import { LogoutWindow } from './Menu';
import Button from './ui/Button';
import { SectionTitle } from './ui/Heading';
import Tile from './ui/Tile';

const TILES = PAGES.flatMap((page) => ('tone' in page ? [page] : []));

/** The first page's large tiles: every page that is not in the tab bar, and the way out (the menu column has that in sight). */
export default function MainMenu() {
  const { t } = useTranslation();
  const place = useMenuPlace();
  const title = useId();
  const [leaving, setLeaving] = useState(false);

  return (
    <nav aria-labelledby={title} className="flex flex-col gap-gutter-sm">
      <SectionTitle id={title}>{t('home.pages')}</SectionTitle>
      {/* Two columns, or one when the phone's text is set so large that a word no longer fits half the screen */}
      <ul className="grid gap-gutter-md [grid-template-columns:repeat(auto-fit,minmax(min(100%,max(8.25rem,calc(50%_-_8px))),1fr))]">
        {TILES.map(({ key, to, name, icon, tone }, index) => {
          const alone = index === TILES.length - 1 && TILES.length % 2 === 1;
          return (
            <li key={key} className={`min-w-0 ${alone ? 'col-span-full' : ''}`}>
              <Tile to={to} icon={icon} tone={tone} title={t(name)} help={t(`home.tiles.${key}`)} wide={alone} />
            </li>
          );
        })}
      </ul>
      {place !== 'column' && <Button look="link" icon="logout" onClick={() => setLeaving(true)} className="mt-gutter-sm self-start">{t('common.logout')}</Button>}
      {leaving && <LogoutWindow onNo={() => setLeaving(false)} />}
    </nav>
  );
}
