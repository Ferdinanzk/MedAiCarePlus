import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { getLineAdmin, isLineAdmin, setLineReminders, type LineAdmin } from '../lib/line-admin-api';
import { formatSince } from './LinePausedBanner';
import Button from './ui/Button';
import Card from './ui/Card';
import Icon from './ui/Icon';
import Notice from './ui/Notice';

/** The admin's switch for LINE medication reminders. Nothing is rendered for a non-admin (403) or on any error. */
export default function LineAdminCard() {
  const { t, i18n } = useTranslation();
  const [admin, setAdmin] = useState<LineAdmin | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    getLineAdmin().then(next => { if (alive && isLineAdmin(next)) setAdmin(next); }, () => { /* 403 or any error: the card stays hidden */ });
    return () => { alive = false; };
  }, []);

  if (!admin) return null;

  // The state flips only after the PUT succeeds. The request has no timeout, so the button stays off until it ends.
  const press = async () => {
    setBusy(true);
    setFailed(false);
    try {
      const next = await setLineReminders(!admin.paused);
      if (!isLineAdmin(next)) throw new Error('bad_body');
      setAdmin(next);
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };

  const { quota } = admin;
  const usage = quota.error ? t('lineAdmin.usageUnavailable')
    : quota.used === null ? t('lineAdmin.usageUnavailable')
    : quota.limit === null ? t('lineAdmin.usageUnlimited', { used: quota.used })
    : t('lineAdmin.usage', { used: quota.used, limit: quota.limit });

  return (
    <Card aria-labelledby="line-admin-title">
      <div className="flex items-start gap-gutter-sm">
        <Icon name={admin.paused ? 'notifications_off' : 'notifications_active'}
          className={`mt-[0.1875rem] text-headline-md ${admin.paused ? 'text-secondary' : 'text-primary'}`} />
        <div className="flex min-w-0 flex-col gap-gutter-xs [overflow-wrap:anywhere]">
          <h2 id="line-admin-title" className="font-title text-title-lg text-on-surface">{t('lineAdmin.title')}</h2>
          <p id="line-admin-state" className="font-label text-label-md text-on-surface">
            {admin.paused
              ? t('lineAdmin.off', { time: formatSince(admin.since, i18n.language), name: admin.changed_by ?? '—' })
              : t('lineAdmin.on')}
          </p>
          <p id="line-admin-help" className="font-body text-body-md text-on-surface-variant">{t('lineAdmin.help')}</p>
          <p className="font-body text-body-md text-on-surface">{usage}</p>
        </div>
      </div>
      <Button look={admin.paused ? 'strong' : 'outlined'} busy={busy} onClick={() => void press()}
        aria-describedby="line-admin-state line-admin-help" className="sm:self-start">
        {t(admin.paused ? 'lineAdmin.resume' : 'lineAdmin.pause')}
      </Button>
      {failed && <Notice role="alert" icon="error" tone="error">{t('lineAdmin.failed')}</Notice>}
    </Card>
  );
}
