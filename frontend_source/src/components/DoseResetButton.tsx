import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ApiError, resetTodayDoses } from '../lib/reachy-api';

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
  const [busy, setBusy] = useState(false);
  const [count, setCount] = useState<number | null>(null);
  const [error, setError] = useState('');

  const reset = async () => {
    if (!window.confirm(t('reachy.resetDosesConfirm'))) return;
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
    <div className="space-y-2">
      <button type="button" onClick={() => void reset()} disabled={disabled || busy}
        className="min-h-12 w-full sm:w-auto px-5 py-3 rounded-xl border border-gray-300 bg-white text-gray-700 font-semibold disabled:opacity-50">
        {t(busy ? 'common.loading' : 'reachy.resetDoses')}
      </button>
      {count !== null && <p role="status" className="rounded-xl bg-blue-50 p-3 text-sm text-blue-800">{t('reachy.resetDosesDone', { count })}</p>}
      {error && <p role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-700">{t(error)}</p>}
    </div>
  );
}
