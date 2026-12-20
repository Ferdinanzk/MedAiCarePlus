import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ConsentApiError, legalLanguage, postConsent, useLegalDocument } from '../lib/consent-api';
import LegalDocument from './LegalDocument';
import Badge from './ui/Badge';
import Button from './ui/Button';
import Card from './ui/Card';
import FormEnd from './ui/FormEnd';
import { PageTitle, SectionTitle } from './ui/Heading';
import Notice from './ui/Notice';
import { Failed, Loading } from './ui/States';

/** The terms to agree to before the app goes on: the notice itself, and both answers always in sight under it. On the
 *  privacy page (`onNotNow`) it is a part of that page. */
export default function ConsentGate({ source = 'reconsent', onNotNow }: { source?: 'reconsent' | 'settings'; onNotNow?: () => void }) {
  const { t, i18n } = useTranslation();
  const { legal, loading, failed, reload } = useLegalDocument(i18n.language);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const accept = async () => {
    if (!legal || saving || legal.language !== legalLanguage(i18n.language)) return;
    setSaving(true);
    setError('');
    try {
      const status = await postConsent({
        kind: 'core', terms_version: legal.terms_version, language: legal.language,
        document_sha256: legal.sha256, scopes: { core: true }, source,
      });
      if (!status.core_current) throw new Error('consent_required');
      window.location.href = '/dashboard';
    } catch (error) {
      if (error instanceof ConsentApiError && error.status === 409) {
        reload();
        setError('legal.documentChanged');
      } else {
        setError('legal.saveFailed');
      }
      setSaving(false);
    }
  };

  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col gap-gutter-lg">
      {onNotNow ? <SectionTitle>{t('legal.gateTitle')}</SectionTitle> : (
        <div className="flex flex-col items-start gap-gutter-xs">
          <Badge tone="look" icon="lock">{t('legal.gateBadge')}</Badge>
          <PageTitle help={t('legal.gateHelp')}>{t('legal.gateTitle')}</PageTitle>
        </div>
      )}
      {loading && <Loading />}
      {failed && <Failed title={t('legal.loadFailed')} onRetry={reload} />}
      {legal && <Card soft raised><LegalDocument document={legal.document} showChanges /></Card>}
      <FormEnd page show={!!error}>
        {error && <Notice role="alert" icon="error" tone="error">{t(error)}</Notice>}
        <div className="flex flex-col gap-gutter-sm sm:flex-row">
          <Button look="filled" onClick={accept} disabled={!legal} busy={saving} className="sm:flex-1">{t('legal.accept')}</Button>
          {onNotNow ? <Button onClick={onNotNow}>{t('legal.notNow')}</Button> : <Button to="/privacy-settings">{t('legal.notNow')}</Button>}
        </div>
      </FormEnd>
    </div>
  );
}
