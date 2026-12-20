import { useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { DoseForm, TimeSlot } from '../lib/scan';
import { buttonTimes, byMouth, clockTimes, DAY_SLOTS, partOfTime, PRESET_TIMES, timeChoices, WEEKDAYS, withoutTime, withTime, type ScheduleTime } from '../lib/when-taken';
import { timeWords, verb } from '../lib/when-words';
import MealChoice from './MealChoice';
import TimeChips from './TimeChips';
import Button from './ui/Button';
import { Panel } from './ui/Card';
import { Field } from './ui/Field';
import { INPUT } from './ui/input';
import Tick from './ui/Tick';

const HEADING = 'font-title text-title-lg text-on-surface';

/** A time of one's own, to the minute. */
function TimeEntry({ label, done, value: start = '', disabled, onDone }: {
  label: string; done: string; value?: string; disabled?: boolean; onDone: (time: string) => void;
}) {
  const [value, setValue] = useState(start);
  return (
    <Field label={label}>
      {(control) => (
        <div className="flex flex-wrap gap-gutter-sm">
          <div className="min-w-0 flex-[2_1_9rem]"><input {...control} type="time" value={value} onChange={(event) => setValue(event.target.value)} className={INPUT} /></div>
          <Button disabled={disabled || !/^\d{2}:\d{2}$/.test(value)} onClick={() => { onDone(value); setValue(''); }} className="flex-[1_1_7rem]">{done}</Button>
        </div>
      )}
    </Field>
  );
}

/**
 * When a medicine is taken, as the form of the Medications page asks it: the parts of the day with their clock times
 * (each can be changed), times of one's own, "only when needed", the days of the week, and before or after meals. It
 * changes the schedule; what the schedule means is lib/when-taken.ts's.
 */
export default function WhenTaken({ schedule, asNeeded, doseForm, maxTimes, onSchedule, onAsNeeded }: {
  schedule: ScheduleTime; asNeeded: boolean; doseForm: DoseForm;
  maxTimes: number;
  onSchedule: (schedule: ScheduleTime) => void; onAsNeeded: (on: boolean) => void;
}) {
  const { t } = useTranslation();
  const title = useId();
  const days = useId();
  // Which time is being changed, or 'other' while one of one's own is being added.
  const [open, setOpen] = useState<TimeSlot | 'other' | null>(null);
  const [someDays, setSomeDays] = useState(schedule.weekdays !== null);
  const { slots, others } = buttonTimes(schedule);
  const weekdays = schedule.weekdays ?? WEEKDAYS;

  const toggleDay = (day: number, on: boolean) => {
    const next = on ? [...weekdays, day].sort() : weekdays.filter((value) => value !== day);
    if (next.length > 0) onSchedule({ ...schedule, weekdays: next.length === 7 ? null : next });   // at least one day
  };

  /** The times to choose from for a part of the day that is chosen. */
  const choices = (slot: TimeSlot, time: string) => {
    const change = (to: string) => { onSchedule(withTime(withoutTime(schedule, time), to)); setOpen(null); };
    return (
      <Panel>
        <p className="pb-gutter-xs font-label text-label-md text-on-surface">{t('when.changeTitle', { part: t(`today.parts.${partOfTime(time)}`), ...verb(doseForm) })}</p>
        <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,4.75rem),1fr))] gap-gutter-sm pb-gutter-sm">
          {timeChoices(slot).filter((choice) => !others.includes(choice)).map((choice) => (
            <button key={choice} type="button" aria-pressed={choice === time} onClick={() => change(choice)}
              className={`min-h-[56px] rounded-md border font-display text-title-md tabular-nums transition-colors duration-100 ${
                choice === time ? 'border-primary bg-primary text-on-primary' : 'border-outline-variant bg-surface-container-lowest text-on-surface hover:bg-surface-container-high'}`}>
              {choice}
            </button>
          ))}
        </div>
        <TimeEntry key={slot} label={t('when.ownTime')} done={t('when.changed')} value={time} onDone={change} />
      </Panel>
    );
  };

  return (
    <div className="flex flex-col gap-section">
      <div role="group" aria-labelledby={title} className="flex flex-col gap-gutter-sm">
        <div>
          <h3 id={title} className={HEADING}>{t('when.title', verb(doseForm))}</h3>
          <p className="font-body text-body-md text-on-surface-variant">{t('when.help')}</p>
        </div>
        {DAY_SLOTS.map((slot) => {
          const time = slots[slot];
          const words = timeWords(t, time ?? PRESET_TIMES[slot]);
          return (
            <div key={slot} className="flex flex-col gap-gutter-sm">
              <div className="flex flex-wrap gap-gutter-sm">
                <Tick checked={time !== null} onChange={() => {
                  setOpen(null);
                  onSchedule(time === null ? withTime(schedule, PRESET_TIMES[slot]) : withoutTime(schedule, time));
                }}>
                  <span className="tabular-nums">{words}</span>
                </Tick>
                {time !== null && (
                  <Button aria-expanded={open === slot} aria-label={t('when.changeOf', { time: words })} icon="schedule"
                    onClick={() => setOpen(open === slot ? null : slot)} className="min-h-[56px] grow">
                    {t('when.change')}
                  </Button>
                )}
              </div>
              {open === slot && time !== null && choices(slot, time)}
            </div>
          );
        })}
        {others.length > 0 && <TimeChips times={others} onRemove={(time) => onSchedule(withoutTime(schedule, time))} />}
        {open === 'other' ? (
          <Panel>
            <TimeEntry label={t('medications.customTimes')} done={t('medications.addTime')}
              disabled={clockTimes(schedule).length >= maxTimes} onDone={(time) => onSchedule(withTime(schedule, time))} />
          </Panel>
        ) : (
          <Button icon="add_circle" onClick={() => setOpen('other')} className="w-full">{t('when.addOther')}</Button>
        )}
        <div className="flex"><Tick checked={asNeeded} onChange={onAsNeeded}>{t('when.asNeeded', verb(doseForm))}</Tick></div>
      </div>

      <div role="group" aria-labelledby={days} className="flex flex-col gap-gutter-sm">
        <h3 id={days} className={HEADING}>{t('when.daysTitle', verb(doseForm))}</h3>
        <div className="flex flex-wrap gap-gutter-sm">
          <Tick choice={days} checked={!someDays} onChange={() => { setSomeDays(false); onSchedule({ ...schedule, weekdays: null }); }}>
            {t('medications.everyDay')}
          </Tick>
          <Tick choice={days} checked={someDays} onChange={() => setSomeDays(true)}>{t('when.onlySomeDays')}</Tick>
        </div>
        {someDays && (
          <div className="flex flex-wrap gap-gutter-sm">
            {WEEKDAYS.map((day) => (
              <Tick key={day} checked={weekdays.includes(day)} onChange={(on) => toggleDay(day, on)}>
                {t('when.weekday', { day: t(`medications.weekday.${day}`) })}
              </Tick>
            ))}
          </div>
        )}
      </div>

      {(byMouth(doseForm) || schedule.before_meals || schedule.after_meals) && (
        <MealChoice marks={schedule} onChange={(marks) => onSchedule({ ...schedule, ...marks })} />
      )}
    </div>
  );
}
