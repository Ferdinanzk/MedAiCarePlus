import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import ConsentGate from '../components/ConsentGate';
import Button from '../components/ui/Button';
import Card from '../components/ui/Card';
import Dialog from '../components/ui/Dialog';
import { TextField } from '../components/ui/Field';
import { PageTitle } from '../components/ui/Heading';
import Notice from '../components/ui/Notice';
import Row from '../components/ui/Row';
import { useConfirm } from '../components/ui/useConfirm';
import { ConsentApiError, deleteAccount, exportAccount, logoutAccount } from '../lib/consent-api';
import { canDownload } from '../lib/kebbi';
import { deleteAllMemory } from '../lib/memory-api';

const TEXT = 'font-body text-body-md text-on-surface-variant';

/** What a person can read, take along and delete, also before the current terms are agreed to (`limited`). */
export default function PrivacySettings({ limited = false }: { limited?: boolean }) {
  const { t } = useTranslation();
  const { ask, confirmWindow } = useConfirm();
  const [reviewing, setReviewing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState<'export' | 'delete' | null>(null);
  const [exportFailed, setExportFailed] = useState(false);
  const [deleteError, setDeleteError] = useState('');
  const [reauthRequired, setReauthRequired] = useState(false);
  const [memoryCleared, setMemoryCleared] = useState<number | null>(null);
  const [memoryFailed, setMemoryFailed] = useState(false);

  const download = async () => {
    setBusy('export');
    setExportFailed(false);
    try {
      await exportAccount();
    } catch {
      setExportFailed(true);
    } finally {
      setBusy(null);
    }
  };

  const forget = async () => {
    if (!await ask(t('memory.deleteAllPrivacyConfirm'), { yes: t('common.delete'), no: t('memory.keepNotes'), danger: true })) return;
    setMemoryFailed(false);
    deleteAllMemory().then(result => setMemoryCleared(result.deleted), () => setMemoryFailed(true));
  };

  const removeAccount = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    setBusy('delete');
    setDeleteError('');
    setReauthRequired(false);
    try {
      const result = await deleteAccount(password || undefined);
      if (!result.deleted) throw new Error('delete_failed');
      logoutAccount();
    } catch (error) {
      if (error instanceof ConsentApiError && error.status === 401 && error.message === 'reauth_required') {
        setReauthRequired(true);
        setDeleteError('legal.reauthRequired');
      } else {
        setDeleteError('legal.deleteFailed');
      }
      setBusy(null);
    } finally {
      setPassword('');
    }
  };

  const keepAccount = () => {
    if (busy) return;
    setConfirmDelete(false);
    setPassword('');
    setDeleteError('');
  };

  return (
    <div className="mx-auto flex max-w-2xl flex-col gap-section">
      <PageTitle help={t('legal.privacyCardDesc')}>{t('legal.privacyCardTitle')}</PageTitle>

      {limited && (
        <Card as="div" raised>
          <p role="status" className="font-body text-body-lg text-on-surface">{t('legal.limitedBanner')}</p>
          <Button look={reviewing ? 'outlined' : 'filled'} icon="description" onClick={() => setReviewing(value => !value)}>
            {t(reviewing ? 'legal.closeReview' : 'legal.reviewTerms')}
          </Button>
        </Card>
      )}
      {limited && reviewing && <ConsentGate source="settings" onNotNow={() => setReviewing(false)} />}

      <ul className="flex flex-col gap-gutter-sm">
        <li><Row to="/terms" icon="description" title={t('register.terms.termsLink')} /></li>
        <li><Row to="/privacy" icon="shield" tone="info" title={t('register.terms.privacyLink')} /></li>
      </ul>

      <div className="flex flex-col gap-gutter-md">
        <Card as="div">
          <p className={TEXT}>{t('legal.exportHelp')}</p>
          {canDownload() ? <Button icon="download" onClick={download} disabled={busy !== null} busy={busy === 'export'}>{t('legal.export')}</Button>
            : <p className={TEXT}>{t('common.downloadElsewhere')}</p>}
          {exportFailed && <Notice role="alert" icon="error" tone="error">{t('legal.exportFailed')}</Notice>}
        </Card>
        <Card as="div">
          <p className={TEXT}>{t('memory.privacyHelp')}</p>
          <Button look="leave" icon="delete" onClick={() => void forget()} disabled={busy !== null}>{t('memory.deleteAll')}</Button>
          {memoryCleared !== null && <Notice role="status" icon="check_circle" tone="fine">{t('memory.deleteAllDone', { count: memoryCleared })}</Notice>}
          {memoryFailed && <Notice role="alert" icon="error" tone="error">{t('memory.saveFailed')}</Notice>}
        </Card>
        <Card as="div">
          <p className={TEXT}>{t('legal.deleteHelp')}</p>
          <Button look="leave" icon="person_off" onClick={() => setConfirmDelete(true)} disabled={busy !== null}>{t('legal.delete')}</Button>
        </Card>
      </div>

      <Button icon="logout" onClick={logoutAccount} disabled={busy !== null} className="self-start">
        {t(reauthRequired ? 'legal.signInAgain' : 'common.logout')}
      </Button>

      {confirmDelete && (
        <Dialog title={t('legal.delete')} icon="warning" warn onClose={keepAccount} buttons={(
          <>
            <Button data-first onClick={keepAccount} disabled={busy !== null}>{t('common.cancel')}</Button>
            <Button look="danger" type="submit" form="delete-account" busy={busy === 'delete'}>{t('legal.delete')}</Button>
          </>
        )}>
          <form id="delete-account" onSubmit={removeAccount} className="flex flex-col gap-gutter-md">
            <p className="text-on-surface">{t('legal.deleteConfirm')}</p>
            <TextField type="password" autoComplete="current-password" label={t('register.password')} help={t('legal.passwordPrompt')}
              value={password} disabled={busy !== null} onChange={event => setPassword(event.target.value)} />
            {deleteError && (
              <Notice role="alert" icon="error" tone="error"
                action={reauthRequired && <Button look="link" icon="login" onClick={logoutAccount}>{t('legal.signInAgain')}</Button>}>
                {t(deleteError)}
              </Notice>
            )}
          </form>
        </Dialog>
      )}
      {confirmWindow}
    </div>
  );
}
