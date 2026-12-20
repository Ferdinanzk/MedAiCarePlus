import { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import LegalDocument from './LegalDocument';
import Button from './ui/Button';
import { ConfirmWindow } from './ui/Dialog';
import FoldCard, { Fold } from './ui/FoldCard';
import Icon from './ui/Icon';
import Notice from './ui/Notice';
import SwitchRow from './ui/SwitchRow';
import { fetchLegal, legalLanguage, postConsent, type LegalResponse } from '../lib/consent-api';
import { getFaceAuthHeaders } from '../lib/face-auth';

interface DoseVideoStatus {
  enabled: boolean;
  public_link: boolean;
  stored: number;
  max_age_hours: number;
}

async function fetchDoseVideoStatus(): Promise<DoseVideoStatus> {
  const response = await fetch('/api/dose-videos/status', { headers: getFaceAuthHeaders(), cache: 'no-store' });
  if (!response.ok) throw new Error('request_failed');
  return response.json();
}

/** Opt-in: a short clip of each recorded dose goes to family with the "dose taken" LINE message
 * (app/services/dose_video.py). Switching on shows the video notice first; switching off deletes clips not yet
 * downloaded. */
export default function DoseVideoCard() {
  const { t, i18n } = useTranslation();
  const [status, setStatus] = useState<DoseVideoStatus | null>(null);
  const [notice, setNotice] = useState<LegalResponse | null>(null);
  const [stopping, setStopping] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const refresh = useCallback(async () => setStatus(await fetchDoseVideoStatus()), []);

  useEffect(() => {
    refresh().catch(() => setError('doseVideo.loadFailed'));
  }, [refresh]);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError('');
    try {
      await action();
    } catch {
      setError('doseVideo.actionFailed');
    } finally {
      setBusy(false);
    }
  };

  const consent = (granted: boolean, legal: LegalResponse) => postConsent({
    kind: 'video', terms_version: legal.terms_version, language: legal.language,
    document_sha256: legal.sha256, scopes: { dose_video: granted }, source: 'settings',
  });

  const toggle = (value: boolean) => {
    if (!value) { setStopping(true); return; }
    void run(async () => setNotice(await fetchLegal('video', i18n.language)));
  };

  const stop = () => run(async () => {
    setStopping(false);
    await consent(false, await fetchLegal('video', i18n.language));
    await refresh();
  });

  const accept = () => run(async () => {
    if (!notice || notice.language !== legalLanguage(i18n.language)) {
      setNotice(await fetchLegal('video', i18n.language));
      return;
    }
    await consent(true, notice);
    setNotice(null);
    await refresh();
  });

  return (
    <FoldCard icon="videocam" title={t('doseVideo.title')} help={status ? t(status.enabled ? 'doseVideo.isOn' : 'doseVideo.isOff') : undefined}>
      <div className="flex flex-col gap-gutter-md">
        {status === null && !error && (
          <p role="status" className="flex items-center gap-gutter-sm font-body text-body-lg text-on-surface-variant">
            <Icon name="progress_activity" className="animate-spin text-headline-md text-primary" />{t('common.loading')}
          </p>
        )}

        {status && !notice && (
          <SwitchRow title={t('doseVideo.switch')} help={t('doseVideo.help', { hours: status.max_age_hours })}
            checked={status.enabled} disabled={busy} onChange={toggle} />
        )}

        {notice && (
          <>
            <div tabIndex={0} role="region" aria-label={t('doseVideo.title')} className="max-h-96 overflow-y-auto rounded-lg bg-surface-container-low p-gutter-md"><LegalDocument document={notice.document} /></div>
            <Button look="filled" busy={busy} onClick={() => void accept()}>{t('doseVideo.accept')}</Button>
            <Button onClick={() => setNotice(null)}>{t('common.cancel')}</Button>
          </>
        )}

        {status?.enabled && !notice && (
          <>
            {!status.public_link && (
              <div>
                <Notice role="alert" icon="warning" tone="look">{t('doseVideo.noPublicLink')}</Notice>
                <Fold title={t('doseVideo.staff')}><p className="font-body text-body-md text-on-surface-variant [overflow-wrap:anywhere]">{t('doseVideo.staffHelp')}</p></Fold>
              </div>
            )}
            <p className="font-body text-body-md text-on-surface-variant">{t('doseVideo.stored', { count: status.stored })}</p>
          </>
        )}

        {error && <Notice role="alert" icon="error" tone="error">{t(error)}</Notice>}
      </div>

      {stopping && (
        <ConfirmWindow danger title={t('doseVideo.offConfirm')} yes={t('doseVideo.offYes')} no={t('doseVideo.offNo')}
          onYes={() => void stop()} onNo={() => setStopping(false)}>{t('doseVideo.offHelp')}</ConfirmWindow>
      )}
    </FoldCard>
  );
}
