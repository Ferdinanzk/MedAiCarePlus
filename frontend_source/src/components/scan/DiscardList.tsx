import { useTranslation } from 'react-i18next';
import Button from '../ui/Button';
import { ConfirmWindow } from '../ui/Dialog';
import Notice from '../ui/Notice';
import type { Question } from '../ui/useQuestion';

/** "Discard all" for a LINE list: one press asks, the second one deletes. */
export default function DiscardList({ question, disabled, error, onAsk, onDiscard }: {
  question: Question<string>; disabled: boolean; error?: string;
  onAsk: () => void; onDiscard: () => void;
}) {
  const { t } = useTranslation();
  return (
    <>
      {error && <Notice role="alert" icon="error" tone="error">{error}</Notice>}
      <Button look="leave" icon="delete" onClick={onAsk} disabled={disabled} className="w-full">{t('scan.discardAll')}</Button>
      {question.about && (
        <ConfirmWindow danger question={question} title={t('scan.discardConfirm')} yes={t('scan.discardYes')} no={t('scan.discardNo')}
          onYes={onDiscard}>{t('scan.discardHelp')}</ConfirmWindow>
      )}
    </>
  );
}
