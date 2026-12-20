import { useEffect, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Bar, BarChart, LabelList, Rectangle, ResponsiveContainer, Tooltip, XAxis } from 'recharts';
import type { BarShapeProps, TooltipContentProps } from 'recharts';
import { fetchInsights, MOODS, weekdayName, type Insight, type Insights, type Mood } from '../lib/insights';
import { moodLook } from '../lib/mood-look';
import { wholePercent } from '../lib/record-words';
import { Fact, Panel } from './ui/Card';
import Icon from './ui/Icon';
import Notice from './ui/Notice';
import { Choices } from './ui/Steps';
import { TONES } from './ui/tones';
import type { IconName } from './ui/icons';

/* Made to be read at a glance by a patient or a caregiver: plain sentences, one bar per weekday with its number on it,
 * and one face per weekday. Every mark answers a tap or a hover with the same details in words; the words always say the
 * same thing as the mark, so nothing depends on color alone. The days themselves are the Record's calendar. */
const STANDS_OUT = 'var(--color-primary)';
const USUAL = 'var(--color-outline-variant)';
const INK = 'var(--color-on-surface)';
const RANGES = ['30', '90'] as const;
const WEEKDAYS = [1, 2, 3, 4, 5, 6, 7];
const FACES: Record<Mood, ReturnType<typeof moodLook>> = {
  neutral: moodLook('neutral'), sad: moodLook('sad'), happy: moodLook('happy'), fear: moodLook('fear'), other: { icon: 'sentiment_surprised', tone: 'info' },
};
const PART = 'flex flex-col gap-gutter-sm border-t border-outline-variant/60 pt-gutter-md';
const TITLE = 'font-title text-title-md text-on-surface';
const LINE = 'font-body text-body-md text-on-surface';

function Chart({ title, subtitle, children }: { title: string; subtitle?: string; children: ReactNode }) {
  return (
    <figure className={PART}>
      <figcaption>
        <h3 className={TITLE}>{title}</h3>
        {subtitle && <p className="font-body text-body-md text-on-surface-variant">{subtitle}</p>}
      </figcaption>
      {children}
    </figure>
  );
}

/** The Record's patterns (app/services/insights.py), loaded when they are opened. */
export default function InsightsPanel() {
  const { t, i18n } = useTranslation();
  const language = i18n.language;
  const [choice, setChoice] = useState<typeof RANGES[number]>(RANGES[0]);
  const range = Number(choice);
  const [data, setData] = useState<Insights | null>(null);
  const [failedRange, setFailedRange] = useState<number | null>(null);
  const [moodDay, setMoodDay] = useState<number | null>(null);

  useEffect(() => {
    let current = true;
    fetchInsights(range)
      .then((result) => { if (current) setData(result); })
      .catch(() => { if (current) setFailedRange(range); });
    return () => { current = false; };
  }, [range]);
  // Loading until the asked range has arrived (or failed); meanwhile the last render stays, dimmed.
  const failed = failedRange === range && data?.range_days !== range;
  const loading = data?.range_days !== range && !failed;

  const moodWord = (mood: Mood) => t(`insights.moodWord.${mood}`);

  const sentence = (insight: Insight): { text: string; icon: IconName; look?: boolean } => {
    const times = t('insights.times', { count: insight.count, total: insight.total });
    if (insight.kind === 'mostly') {
      return { text: `${t('insights.mostly', { emotion: moodWord(insight.emotion) })} · ${times}`,
        icon: FACES[insight.emotion].icon };
    }
    const name = insight.group === 'weekday' ? weekdayName(insight.key, language) : t(`insights.when.${insight.key}`);
    if (insight.kind === 'missed') {
      return { text: `${t(`insights.missed.${insight.group}`, { name })} · ${times}`,
        icon: 'error', look: true };
    }
    return { text: `${t(`insights.mood.${insight.group}`, { name, emotion: moodWord(insight.emotion) })} · ${times}`,
      icon: FACES[insight.emotion].icon };
  };

  let body: ReactNode;
  if (!data) {
    body = <p role={failed ? 'alert' : 'status'} className={LINE}>{failed ? t('insights.failed') : t('insights.loading')}</p>;
  } else if (data.totals.due === 0) {
    body = <p className={LINE}>{t('insights.empty')}</p>;
  } else {
    const totals = data.totals;

    // Missed by weekday: the weekday a pattern names is the dark one
    const flagged = new Set(data.insights
      .filter((i): i is Extract<Insight, { kind: 'missed'; group: 'weekday' }> => i.kind === 'missed' && i.group === 'weekday')
      .map((i) => i.key));
    const missedRows = data.weekdays.map((w) => ({
      label: weekdayName(w.weekday, language, 'short'), name: weekdayName(w.weekday, language), missed: w.missed, due: w.due,
      highlight: flagged.has(w.weekday),
    }));
    type MissedRow = typeof missedRows[number];
    const missedShape = (props: BarShapeProps) => {
      const row = props.payload as MissedRow;
      return <Rectangle x={props.x} y={props.y} width={props.width} height={props.height}
        fill={row.highlight ? STANDS_OUT : USUAL} radius={[6, 6, 0, 0]} />;
    };
    const missedTooltip = ({ active, payload }: TooltipContentProps) => {
      const row = active ? payload?.[0]?.payload as MissedRow | undefined : undefined;
      if (!row) return null;
      return <div className={`rounded-md border border-outline-variant bg-surface-container-lowest px-gutter-md py-gutter-sm shadow-md ${LINE}`}>
        {t('insights.byWeekday.tooltip', { name: row.name, count: row.missed, total: row.due })}</div>;
    };

    // Mood by weekday: the face of the pattern that names the weekday, else the most common one
    const moodPattern = new Map(data.insights
      .filter((i): i is Extract<Insight, { kind: 'mood'; group: 'weekday' }> => i.kind === 'mood' && i.group === 'weekday')
      .map((i) => [i.key, i.emotion]));
    const moodOf = (weekday: number): Mood | null => {
      const entry = data.weekdays.find((w) => w.weekday === weekday);
      if (!entry || !entry.readings) return null;
      return moodPattern.get(weekday) ?? MOODS.reduce((best, mood) => (entry.moods[mood] > entry.moods[best] ? mood : best), 'neutral' as Mood);
    };
    const moodText = (weekday: number) => {
      const entry = data.weekdays.find((w) => w.weekday === weekday);
      const name = weekdayName(weekday, language);
      if (!entry || !entry.readings) return t('insights.mood.noReadings', { name });
      const parts = MOODS.filter((mood) => entry.moods[mood] > 0).map((mood) => `${t(`insights.moodName.${mood}`)} ${entry.moods[mood]}`);
      return t('insights.mood.breakdown', { name, list: parts.join(' · '), total: entry.readings });
    };

    body = (
      <div className={`flex flex-col gap-gutter-lg transition-opacity ${loading ? 'opacity-60' : ''}`} aria-busy={loading}>
        {failed && <Notice role="alert" icon="error" tone="error">{t('insights.failed')}</Notice>}
        <ul className={LINE}>
          <li>{t('insights.kpi.taken', { taken: totals.taken, due: totals.due, percent: wholePercent(totals.adherence) })}</li>
          <li>{t('insights.kpi.missed', { count: totals.missed })}</li>
        </ul>

        <section className={PART} aria-labelledby="insights-noticed">
          <h3 id="insights-noticed" className={TITLE}>{t('insights.noticed')}</h3>
          {data.insights.length === 0 ? <p className={LINE}>{t('insights.nothingNoticed')}</p> : (
            <ul className="flex flex-col gap-gutter-sm">
              {data.insights.map((insight, index) => {
                const { text, ...look } = sentence(insight);
                return <li key={index}><Fact {...look}>{text}</Fact></li>;
              })}
            </ul>
          )}
          <p className="font-body text-body-md text-on-surface-variant">{t('doseEmotion.disclaimer')}</p>
        </section>

        <Chart title={t('insights.byWeekday.title')} subtitle={t('insights.byWeekday.subtitle')}>
          {totals.missed === 0 ? <p className={LINE}>{t('insights.byWeekday.none')}</p> : (
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={missedRows} margin={{ top: 24, right: 4, left: 4, bottom: 0 }} barCategoryGap="25%">
                  <XAxis dataKey="label" tick={{ fill: INK, fontSize: 16 }} tickLine={false} axisLine={{ stroke: USUAL }} interval={0} />
                  <Tooltip content={missedTooltip} cursor={{ fill: 'var(--color-surface-container-low)' }} />
                  <Bar dataKey="missed" maxBarSize={40} shape={missedShape} isAnimationActive={false}>
                    <LabelList dataKey="missed" position="top" fill={INK} fontSize={18} fontWeight={700} />
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </Chart>

        <Chart title={t('insights.moodWeek.title')} subtitle={t('insights.tapHint')}>
          <div className="grid grid-cols-7 gap-[min(0.25rem,1vw)]">
            {WEEKDAYS.map((weekday) => {
              const mood = moodOf(weekday);
              const selected = moodDay === weekday;
              return (
                <button key={weekday} type="button" onClick={() => setMoodDay((old) => (old === weekday ? null : weekday))}
                  aria-pressed={selected} aria-label={moodText(weekday)} title={moodText(weekday)}
                  className={`flex min-h-[64px] min-w-0 flex-col items-center gap-gutter-xs rounded-md border py-gutter-sm font-label text-[min(1rem,4vw)] leading-tight text-on-surface hover:bg-surface-container-low ${
                    selected ? 'border-primary bg-surface-container-low' : 'border-transparent'}`}>
                  <span className="text-on-surface-variant">{weekdayName(weekday, language, 'narrow')}</span>
                  <span aria-hidden="true" className={`flex h-[min(2.25rem,9vw)] w-[min(2.25rem,9vw)] items-center justify-center rounded-full text-[min(1.5rem,6vw)] ${
                    TONES[mood ? FACES[mood].tone : 'quiet']}`}>{mood && <Icon name={FACES[mood].icon} />}</span>
                  <span>{mood ? t(`insights.moodName.${mood}`) : '—'}</span>
                </button>
              );
            })}
          </div>
          <Panel><p aria-live="polite" className={LINE}>{moodDay ? moodText(moodDay) : t('insights.moodWeek.hint')}</p></Panel>
        </Chart>
      </div>
    );
  }

  return (
    <section id="insights" className="flex flex-col gap-gutter-md" aria-label={t('record.patterns')}>
      <p className="font-body text-body-md text-on-surface-variant">{t('insights.subtitle')}</p>
      <Choices label={t('insights.period')} value={choice} onChange={(value) => { setChoice(value); setMoodDay(null); }}
        options={RANGES.map((value) => ({ value, label: t('insights.lastDays', { count: Number(value) }) }))} />
      {body}
    </section>
  );
}
