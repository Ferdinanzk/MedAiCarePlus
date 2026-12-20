import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { getLiveHold, isLiveHold, setLiveHold } from '../lib/live-admin-api';
import Card from './ui/Card';
import Icon from './ui/Icon';
import Notice from './ui/Notice';
import SwitchRow, { Switches } from './ui/SwitchRow';

export default function LiveHoldAdminCard() {
  const { t } = useTranslation();
  const [hold, setHold] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    getLiveHold().then(value => { if (alive && isLiveHold(value)) setHold(value.hold); }, () => { /* non-admin */ });
    return () => { alive = false; };
  }, []);

  if (hold === null) return null;
  const change = async () => {
    setBusy(true);
    setFailed(false);
    try {
      const next = await setLiveHold(!hold);
      if (!isLiveHold(next)) throw new Error('bad_body');
      setHold(next.hold);
    } catch { setFailed(true); } finally { setBusy(false); }
  };

  return (
    <Card aria-labelledby="live-hold-title">
      <div className="flex items-start gap-gutter-sm">
        <Icon name="shield" className="mt-[0.1875rem] text-headline-md text-primary" />
        <div className="flex min-w-0 flex-col gap-gutter-xs">
          <h2 id="live-hold-title" className="font-title text-title-lg text-on-surface [overflow-wrap:anywhere]">{t('liveHold.title')}</h2>
          <p id="live-hold-help" className="font-body text-body-md text-on-surface-variant">{t('liveHold.help')}</p>
        </div>
      </div>
      <Switches><SwitchRow title={t('liveHold.label')} checked={hold} disabled={busy} onChange={() => void change()} /></Switches>
      {failed && <Notice role="alert" icon="error" tone="error">{t('liveHold.failed')}</Notice>}
    </Card>
  );
}
