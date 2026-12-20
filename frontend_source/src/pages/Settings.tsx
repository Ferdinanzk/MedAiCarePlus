import { useTranslation } from 'react-i18next';
import { Navigate, useParams } from 'react-router-dom';
import AiConnectionsCard from '../components/AiConnectionsCard';
import LineAdminCard from '../components/LineAdminCard';
import LiveHoldAdminCard from '../components/LiveHoldAdminCard';
import NotificationSettingsForm from '../components/NotificationSettingsForm';
import ReachyCard from '../components/ReachyCard';
import FoldCard from '../components/ui/FoldCard';
import { PageTitle } from '../components/ui/Heading';
import Row from '../components/ui/Row';

const SECTIONS = [
  { key: 'reminders', to: '/settings/reminders', icon: 'notifications_active', tone: 'fine' },
  { key: 'robot', to: '/settings/robot', icon: 'smart_toy', tone: 'info' },
  { key: 'privacy', to: '/privacy-settings', icon: 'shield', tone: 'fine' },
] as const;

/** Settings: what a patient may want to change, one row each, and what family or staff set up behind one fold. */
export default function Settings() {
  const { t } = useTranslation();
  const { section } = useParams();
  const row = (key: string) => ({ title: t(`settings.sections.${key}.title`), children: t(`settings.sections.${key}.help`) });

  if (!section) {
    return (
      <div className="mx-auto flex max-w-2xl flex-col gap-section">
        <PageTitle>{t('menu.settings')}</PageTitle>
        <nav aria-label={t('menu.settings')} className="flex flex-col gap-section">
          <ul className="flex flex-col gap-gutter-sm">
            {SECTIONS.map(({ key, to, icon, tone }) => <li key={key}><Row to={to} icon={icon} tone={tone} {...row(key)} /></li>)}
          </ul>
          <FoldCard icon="family_restroom" title={t('settings.forHelpers')}>
            <Row to="/settings/system" icon="build" tone="quiet" {...row('system')} />
          </FoldCard>
        </nav>
      </div>
    );
  }

  if (section !== 'reminders' && section !== 'robot' && section !== 'system') return <Navigate to="/settings" replace />;
  return (
    <div className="mx-auto flex max-w-2xl flex-col gap-section">
      <PageTitle help={section === 'system' ? t('settings.sections.system.help') : undefined}>{t(`settings.sections.${section}.title`)}</PageTitle>
      {section === 'reminders' && <NotificationSettingsForm part="reminders" />}
      {section === 'robot' && <ReachyCard><NotificationSettingsForm part="robot" /></ReachyCard>}
      {section === 'system' && <><AiConnectionsCard /><LineAdminCard /><LiveHoldAdminCard /></>}
    </div>
  );
}
