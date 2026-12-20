import { useTranslation } from 'react-i18next';
import type { TodayMedication } from '../hooks/useTodayDoses';
import { doseAmount } from '../lib/dose-words';
import { mealLine } from '../lib/when-words';
import { Panel } from './ui/Card';
import Icon from './ui/Icon';

/** The medicine to take, in its grey box: its name, how much, before or after meals. `id` is the name's, for its buttons. */
export default function MedicinePanel({ dose, id, as: Name = 'p', small = false }: {
  dose: Pick<TodayMedication, 'name' | 'dosage' | 'dose_form' | 'schedule_time'> & { units_per_dose?: number }; id?: string; as?: 'h2' | 'h3' | 'p';
  /** Beside the one to take now. */
  small?: boolean;
}) {
  const { t } = useTranslation();
  const meal = mealLine(t, dose.schedule_time, dose.dose_form ?? 'solid_oral');
  return (
    <Panel>
      <Name id={id} className={`text-on-surface [overflow-wrap:anywhere] ${small ? 'font-title text-title-lg' : 'font-headline text-headline-md'}`}>{dose.name}</Name>
      <p className="font-body text-body-lg text-on-surface-variant">{doseAmount(dose, t)}</p>
      {meal && (
        <p className="flex items-center gap-gutter-xs pt-gutter-xs font-body text-body-md text-primary">
          <Icon name="restaurant" className="text-title-md" />{meal}
        </p>
      )}
    </Panel>
  );
}
