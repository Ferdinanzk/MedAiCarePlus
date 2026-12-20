import { useTranslation } from 'react-i18next';
import type { DoseState } from '../lib/day-plan';
import type { DoseEmotion } from '../lib/dose-emotion';
import DoseBadge from './DoseBadge';
import DoseEmotionChip from './DoseEmotionChip';
import TakenDoseDetails from './TakenDoseDetails';
import { Fold } from './ui/FoldCard';

/** Whether a dose has a reading of the face that its details do not show: family said "not taken", or it was undone. */
const keepsExpression = (dose: { status: string; emotion?: DoseEmotion | null }) =>
  !!dose.emotion?.dominant && dose.status !== 'taken' && dose.status !== 'pending_confirmation';

/** Such readings, marked, always in sight; the medicine is named where several stand together. */
export function KeptExpression({ doses, named = false }: {
  doses: { id: number; name: string; status: string; emotion?: DoseEmotion | null }[]; named?: boolean;
}) {
  const { t } = useTranslation();
  const kept = doses.filter(keepsExpression);
  if (kept.length === 0) return null;
  return (
    <div className="flex flex-col gap-gutter-xs font-body text-body-md text-on-surface-variant">
      {kept.map(({ id, name, emotion }) => (
        <div key={id}>
          {named && <p className="[overflow-wrap:anywhere]">{name}</p>}
          <DoseEmotionChip dominant={emotion!.dominant} score={emotion!.score} occluded={emotion!.mostly_occluded}
            uncertain={emotion!.uncertain} notTaken={emotion!.not_taken} />
        </div>
      ))}
      <p>{t('doseEmotion.disclaimer')}</p>
    </div>
  );
}

/** One medicine among several of a time: its name and what became of it; how it was recorded opens under it. */
export default function DoseRow({ id, name, amount, state, title, help }: {
  id: number; name: string; amount: string; state: DoseState; title: string; help?: string;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-col gap-gutter-xs">
      <p className="font-title text-title-md text-on-surface [overflow-wrap:anywhere]">{name}</p>
      {amount && <p className="font-body text-body-md text-on-surface-variant">{amount}</p>}
      <div><DoseBadge state={state} small>{title}</DoseBadge></div>
      {help && <p className="whitespace-pre-line font-body text-body-md text-on-surface-variant [overflow-wrap:anywhere]">{help}</p>}
      {(state === 'taken' || state === 'awaiting') && (
        <Fold title={t('doseDetails.show')}><TakenDoseDetails intakeId={id} /></Fold>
      )}
    </div>
  );
}
