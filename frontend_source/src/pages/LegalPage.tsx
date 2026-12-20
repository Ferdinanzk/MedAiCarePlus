import { useEffect } from 'react';
import { useLocation } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import LegalDocument, { Bold } from '../components/LegalDocument';
import Badge from '../components/ui/Badge';
import Button from '../components/ui/Button';
import Card from '../components/ui/Card';
import Frame from '../components/ui/Frame';
import { PageTitle } from '../components/ui/Heading';
import { Failed, Loading } from '../components/ui/States';
import { useLegalDocument } from '../lib/consent-api';
import { getFaceSession } from '../lib/face-auth';

/** The notice to read, with or without a login. The terms and the privacy policy are one text: /privacy opens it at the
 *  part about the data. */
export default function LegalPage() {
  const { t, i18n } = useTranslation();
  const { pathname } = useLocation();
  const { legal, loading, failed, reload } = useLegalDocument(i18n.language);
  const privacy = pathname === '/privacy';

  useEffect(() => {
    if (!legal) return;
    if (privacy) document.getElementById('data')?.scrollIntoView();
    else window.scrollTo(0, 0);
  }, [legal, privacy]);

  return (
    <Frame back={{ to: '/', label: t('nav.home'), name: t('menu.home') }}>
      <div className="mx-auto flex max-w-2xl flex-col gap-gutter-lg">
        {loading && <Loading />}
        {failed && <Failed title={t('legal.loadFailed')} onRetry={reload} />}
        {legal && (
          <>
            <div className="flex flex-col items-start gap-gutter-xs">
              <Badge tone="info">{t('legal.version', { version: legal.terms_version })}</Badge>
              <PageTitle><Bold>{legal.document.title}</Bold></PageTitle>
            </div>
            <Card soft>
              <LegalDocument document={legal.document} titled />
              <div className="flex flex-col gap-gutter-sm border-t border-outline-variant/40 pt-gutter-md sm:flex-row">
                {getFaceSession() ? <Button look="filled" to="/privacy-settings" className="sm:flex-1">{t('legal.toPrivacySettings')}</Button>
                  : <Button look="filled" to="/login" className="sm:flex-1">{t('legal.toLogin')}</Button>}
                {privacy ? <Button to="/terms" className="sm:flex-1">{t('legal.fromTheTop')}</Button>
                  : <Button to="/privacy" className="sm:flex-1">{t('legal.toData')}</Button>}
              </div>
            </Card>
          </>
        )}
      </div>
    </Frame>
  );
}
