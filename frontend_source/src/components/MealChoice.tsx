import { useId } from 'react';
import { useTranslation } from 'react-i18next';
import type { MealSlot } from '../lib/scan';
import Tick from './ui/Tick';

export type MealMarks = Record<MealSlot, boolean>;
const CHOICES: (MealSlot | null)[] = ['before_meals', 'after_meals', null];

/** Before or after meals: one choice, and "not written, or not sure" claims nothing. Older medicines can carry both
 *  marks; then nothing is chosen until somebody does. */
export default function MealChoice({ marks, onChange }: { marks: MealMarks; onChange: (marks: MealMarks) => void }) {
  const { t } = useTranslation();
  const id = useId();
  const both = marks.before_meals && marks.after_meals;
  const chosen = marks.before_meals ? 'before_meals' : marks.after_meals ? 'after_meals' : null;
  return (
    <div role="radiogroup" aria-labelledby={id} className="flex flex-col gap-gutter-sm">
      <h3 id={id} className="font-title text-title-lg text-on-surface">{t('when.mealTitle')}</h3>
      {both && <p className="font-body text-body-md text-on-surface-variant">{t('when.mealBoth')}</p>}
      <div className="flex flex-wrap gap-gutter-sm">
        {CHOICES.map((mark) => (
          <Tick key={mark ?? 'unknown'} choice={id} checked={!both && chosen === mark}
            onChange={() => onChange({ before_meals: mark === 'before_meals', after_meals: mark === 'after_meals' })}>
            {t(`when.meals.${mark ?? 'unknown'}`)}
          </Tick>
        ))}
      </div>
    </div>
  );
}
