import { useTranslation } from 'react-i18next';
import { byTime, dayPart } from '../lib/day-plan';
import { doseGroups } from '../lib/dose-groups';
import { DOSE_LOOK } from '../lib/dose-look';
import { groupNames, recordWords, takenWords } from '../lib/dose-words';
import { clockTime } from '../lib/doses';
import { dayOf, type IntakeRecord } from '../lib/record-doses';
import { isoDate } from '../lib/scan';
import DoseBadge from './DoseBadge';
import DoseRow, { KeptExpression } from './DoseRow';
import TakenDoseDetails from './TakenDoseDetails';
import Row from './ui/Row';

const amountOf = (dose: IntakeRecord) => (dose.dosage && !dose.medication_name.includes(dose.dosage) ? dose.dosage : '');

/**
 * The doses of one day, the latest time first: a row for each time and what became of it (twelve medicines taken
 * together are one row). It shows when a medicine was really taken; its planned time is called planned.
 */
export default function RecordRows({ doses }: { doses: IntakeRecord[] }) {
  const { t } = useTranslation();
  const today = isoDate(new Date());
  // Today a late medicine may still be due: the Today page decides, this page only reports that nothing was recorded.
  const words = (dose: IntakeRecord) => {
    const said = recordWords(dose, t);
    return dayOf(dose) === today && (said.state === 'missed' || said.state === 'unrecorded')
      ? { state: 'unrecorded' as const, title: t('record.lateToday') } : said;
  };
  return (
    <ul className="flex flex-col gap-gutter-sm">
      {byTime(doses).reverse().flatMap(({ at, doses: together }) => doseGroups(together, (dose) => words(dose).state).map(({ state, doses: same }) => {
        const { icon, tone } = DOSE_LOOK[state];
        const [first] = same, single = same.length === 1;
        const named = same.map((dose) => ({ ...dose, name: dose.medication_name }));
        const clocks = new Set(same.map((dose) => clockTime(dose.taken_at)));
        const title = state === 'taken' ? takenWords(same, t) : words(first).title;
        const details = single ? (state === 'taken' || state === 'awaiting') && <TakenDoseDetails intakeId={first.id} /> : (
          <ul className="flex flex-col gap-gutter-md">
            {same.map((dose) => (
              <li key={dose.id}>
                <DoseRow id={dose.id} name={dose.medication_name} amount={amountOf(dose)} {...words(dose)} />
              </li>
            ))}
          </ul>
        );
        return (
          <li key={first.id}>
            <Row icon={state === 'taken' ? 'check' : icon} tone={tone} edge={tone === 'look' ? 'look' : 'none'}
              time={state !== 'taken' ? clockTime(at) : clocks.size === 1 ? clockTime(first.taken_at) : undefined}
              title={single ? [first.medication_name, amountOf(first)].filter(Boolean).join(' ') : groupNames(state, named, t)}
              badge={<DoseBadge state={state} small>{title}</DoseBadge>}
              fold={details ? { title: t('doseDetails.show'), children: details } : undefined}
              below={<KeptExpression doses={named} named={!single} />}>
              {t(`today.parts.${dayPart(first.scheduled_time)}`)} · {t('today.planned', { time: clockTime(at) })}
            </Row>
          </li>
        );
      }))}
    </ul>
  );
}
