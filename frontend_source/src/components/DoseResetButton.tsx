import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ApiError, resetTodayDoses } from '../lib/reachy-api';
import Button from './ui/Button';
import Notice from './ui/Notice';
import { useConfirm } from './ui/useConfirm';

const REFUSALS: Record<string, string> = {
  dose_task_running: 'reachy.resetDosesTaskRunning',
  monitor_in_progress: 'reachy.resetDosesMonitorRunning',
  medicine_in_progress: 'reachy.resetDosesMedicineRunning',
  dose_reset_busy: 'reachy.resetDosesBusy',
  confirmation_spans_other_doses: 'reachy.resetDosesSharedConfirmation',
  demo_mode_disabled: 'reachy.resetDosesDisabled',
};

export default function DoseResetButton({ disabled }: { disabled: boolean }) {
  const { t } = useTranslation();
  const { ask, confirmWindow } = useConfirm();
  const [busy, setBusy] = useState(false);
  const [count, setCount] = useState<number | null>(null);
  const [error, setError] = useState('');

  const reset = async () => {
    if (!await ask(t('reachy.resetDosesConfirm'), { yes: t('reachy.resetDosesYes'), danger: true })) return;
    setBusy(true);
    setCount(null);
    setError('');
    try {
      const result = await resetTodayDoses();
      setCount(result.reset);
    } catch (cause) {
      setError(cause instanceof ApiError
        ? REFUSALS[cause.message] ?? 'reachy.resetDosesFailed' : 'reachy.resetDosesFailed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-gutter-sm">
      <Button look="leave" icon="undo" onClick={() => void reset()} disabled={disabled} busy={busy}>
        {t(busy ? 'common.loading' : 'reachy.resetDoses')}
      </Button>
      {count !== null && <Notice role="status" icon="check_circle" tone="fine">{t('reachy.resetDosesDone', { count })}</Notice>}
      {error && <Notice role="alert" icon="error" tone="error">{t(error)}</Notice>}
      {confirmWindow}
    </div>
  );
}
