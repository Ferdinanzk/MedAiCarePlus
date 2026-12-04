import { useEffect, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, CircleAlert, Clock, Frown, Lightbulb, Minus, ScanFace, Smile, X } from 'lucide-react';
import { Bar, BarChart, LabelList, Rectangle, ResponsiveContainer, Tooltip, XAxis } from 'recharts';
import type { BarShapeProps, TooltipContentProps } from 'recharts';
import { fetchInsights, MOODS, weekdayName, type Insight, type InsightDay, type Insights, type Mood } from '../lib/insights';

/* Made to be read at a glance by a patient or a caregiver: plain sentences, a month calendar with a check or a cross
 * per day, one bar per weekday with its number on it, and one face per weekday. Every mark answers a tap or a hover
 * with the same details in words. Colors: missed is the status red, all taken the status green, everything usual gray;
 * the icon and the words always say the same thing, so nothing depends on color alone. */
const RED = '#d03b3b';
const GRAY = '#c3c2b7';
const INK = '#0b0b0b';
const RANGES = [30, 90] as const;
const WEEKDAYS = [1, 2, 3, 4, 5, 6, 7];
const MOOD_FACE: Record<Mood, string> = { neutral: '😐', sad: '😢', happy: '😊', fear: '😟', other: '😮' };
const MOOD_RING: Record<Mood, string> = {
  neutral: 'bg-gray-100', sad: 'bg-blue-100', happy: 'bg-green-100', fear: 'bg-purple-100', other: 'bg-orange-100',
};

type DayState = 'all' | 'missed' | 'skipped' | 'waiting' | 'none';
const DAY_STYLE: Record<DayState, string> = {
  all: 'border-green-200 bg-green-50 text-green-700',
  missed: 'border-red-200 bg-red-50 text-red-700',
  skipped: 'border-amber-200 bg-amber-50 text-amber-700',
  waiting: 'border-gray-200 bg-gray-50 text-gray-500',
  none: 'border-gray-100 bg-white text-gray-300',
};
const DAY_ICON: Record<DayState, ReactNode> = {
  all: <Check className="h-4 w-4" aria-hidden="true" />,
  missed: <X className="h-4 w-4" aria-hidden="true" />,
  skipped: <Minus className="h-4 w-4" aria-hidden="true" />,
  waiting: <Clock className="h-4 w-4" aria-hidden="true" />,
  none: null,
};

function stateOf(day: InsightDay): DayState {
  if (!day.due) return 'none';
  if (day.missed) return 'missed';
  if (day.skipped) return 'skipped';
  if (day.awaiting || day.overdue) return 'waiting';
  return 'all';
}

function isoOf(date: Date): string {
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
}

function dateOf(iso: string): Date {
  const [year, month, day] = iso.split('-').map(Number);
  return new Date(year, month - 1, day);
}

/** The calendar's weeks (Monday first) from the week of `start` to the week of `end`; days outside are null. */
function weeksOf(start: string, end: string): (string | null)[][] {
  const first = dateOf(start);
  const cursor = new Date(first);
  cursor.setDate(cursor.getDate() - ((cursor.getDay() + 6) % 7));
  const weeks: (string | null)[][] = [];
  while (isoOf(cursor) <= end) {
    const week: (string | null)[] = [];
    for (let i = 0; i < 7; i += 1) {
      const iso = isoOf(cursor);
      week.push(iso >= start && iso <= end ? iso : null);
      cursor.setDate(cursor.getDate() + 1);
    }
    weeks.push(week);
  }
  return weeks;
}

function shortName(name: string | null): string {
  const line = (name ?? '').split('\n')[0].trim();
  return line.length > 28 ? `${line.slice(0, 27)}…` : line;
}

function Card({ title, subtitle, children }: { title: string; subtitle?: string; children: ReactNode }) {
  return (
    <figure className="rounded-2xl border border-gray-100 bg-white p-4 shadow-sm lg:p-5">
      <figcaption className="mb-3">
        <h4 className="text-lg font-semibold text-gray-900">{title}</h4>
        {subtitle && <p className="text-sm text-gray-500">{subtitle}</p>}
      </figcaption>
      {children}
    </figure>
  );
}

function Tile({ label, value, detail }: { label: string; value: ReactNode; detail?: string }) {
  return (
    <div className="rounded-xl border border-gray-100 bg-white p-4 shadow-sm">
      <p className="text-sm text-gray-600">{label}</p>
      <p className="mt-1 text-2xl font-semibold text-gray-900">{value}</p>
      {detail && <p className="mt-0.5 text-sm text-gray-500">{detail}</p>}
    </div>
  );
}

/** The words under a chart that say what the tapped or hovered mark shows. */
function Readout({ children }: { children: ReactNode }) {
  return <p className="mt-3 min-h-[3rem] rounded-xl bg-gray-50 px-3 py-2 text-base text-gray-800" aria-live="polite">{children}</p>;
}

/** The dashboard's Insights area (app/services/insights.py). */
export default function InsightsPanel() {
  const { t, i18n } = useTranslation();
  const language = i18n.language;
  const [range, setRange] = useState<number>(RANGES[0]);
  const [data, setData] = useState<Insights | null>(null);
  const [failedRange, setFailedRange] = useState<number | null>(null);
  const [day, setDay] = useState<string | null>(null);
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
  const longDate = (iso: string) => dateOf(iso).toLocaleDateString(language, { weekday: 'long', month: 'long', day: 'numeric' });

  const sentence = (insight: Insight): { text: string; icon: ReactNode } => {
    const times = t('insights.times', { count: insight.count, total: insight.total });
    if (insight.kind === 'mostly') {
      return { text: `${t('insights.mostly', { emotion: moodWord(insight.emotion) })} · ${times}`,
        icon: <ScanFace className="h-6 w-6 text-gray-500" aria-hidden="true" /> };
    }
    const name = insight.group === 'weekday' ? weekdayName(insight.key, language) : t(`insights.when.${insight.key}`);
    if (insight.kind === 'missed') {
      return { text: `${t(`insights.missed.${insight.group}`, { name })} · ${times}`,
        icon: <CircleAlert className="h-6 w-6 text-red-600" aria-hidden="true" /> };
    }
    return { text: `${t(`insights.mood.${insight.group}`, { name, emotion: moodWord(insight.emotion) })} · ${times}`,
      icon: insight.emotion === 'happy' ? <Smile className="h-6 w-6 text-green-700" aria-hidden="true" />
        : <Frown className="h-6 w-6 text-blue-600" aria-hidden="true" /> };
  };

  const filters = (
    <div className="flex flex-wrap gap-2" role="group" aria-label={t('insights.period')}>
      {RANGES.map((value) => (
        <button key={value} type="button" onClick={() => { setRange(value); setDay(null); setMoodDay(null); }} aria-pressed={range === value}
          className={`rounded-full border px-4 py-2 text-base font-medium transition-colors ${range === value
            ? 'border-[#0057B8] bg-[#0057B8] text-white' : 'border-gray-200 bg-white text-gray-700 hover:bg-gray-50'}`}>
          {t('insights.lastDays', { count: value })}
        </button>
      ))}
    </div>
  );

  let body: ReactNode;
  if (!data) {
    body = <p className="rounded-xl bg-white p-6 text-center text-gray-500 shadow-sm">{failed ? t('insights.failed') : t('insights.loading')}</p>;
  } else if (data.totals.due === 0) {
    body = <p className="rounded-xl bg-white p-6 text-center text-gray-500 shadow-sm">{t('insights.empty')}</p>;
  } else {
    const totals = data.totals;
    const usual = data.insights.find((insight) => insight.kind === 'mostly');
    const byDay = new Map(data.days.map((d) => [d.day, d]));

    // The calendar: what the tapped (or else hovered) day says
    const dayText = (iso: string) => {
      const entry = byDay.get(iso);
      if (!entry || !entry.due) return t('insights.calendar.noMedicine', { date: longDate(iso) });
      const missed = data.doses.filter((d) => d.at.startsWith(iso) && d.status === 'missed')
        .map((d) => `${d.at.slice(11, 16)} ${shortName(d.medicine)}`);
      return [t('insights.calendar.taken', { date: longDate(iso), taken: entry.taken, due: entry.due }),
        missed.length ? t('insights.calendar.missedList', { list: missed.join('、') }) : '',
        entry.skipped ? t('insights.calendar.skipped', { count: entry.skipped }) : ''].filter(Boolean).join(' ');
    };

    // Missed by weekday: the weekday a pattern names is the one in red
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
        fill={row.highlight ? RED : GRAY} radius={[6, 6, 0, 0]} />;
    };
    const missedTooltip = ({ active, payload }: TooltipContentProps) => {
      const row = active ? payload?.[0]?.payload as MissedRow | undefined : undefined;
      if (!row) return null;
      return <div className="rounded-lg border border-gray-200 bg-white px-3 py-2 text-base shadow-md">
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
      <div className={`space-y-4 transition-opacity ${loading ? 'opacity-60' : ''}`} aria-busy={loading}>
        {failed && <p role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-700">{t('insights.failed')}</p>}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Tile label={t('insights.kpi.taken')} value={totals.adherence === null ? '—' : `${totals.adherence}%`}
            detail={t('insights.kpi.takenDetail', { taken: totals.taken, due: totals.due })} />
          <Tile label={t('insights.kpi.missed')} value={t('insights.kpi.missedValue', { count: totals.missed })}
            detail={t('insights.kpi.missedDetail', { due: totals.due })} />
          <Tile label={t('insights.kpi.usual')}
            value={usual?.kind === 'mostly' ? <span>{MOOD_FACE[usual.emotion]} {t(`insights.moodName.${usual.emotion}`)}</span> : '—'}
            detail={usual?.kind === 'mostly' ? t('insights.times', { count: usual.count, total: usual.total }) : undefined} />
        </div>

        <section className="rounded-2xl border border-gray-100 bg-white p-4 shadow-sm lg:p-5" aria-labelledby="insights-noticed">
          <h4 id="insights-noticed" className="mb-3 flex items-center gap-2 text-lg font-semibold text-gray-900">
            <Lightbulb className="h-5 w-5 text-amber-500" aria-hidden="true" />{t('insights.noticed')}
          </h4>
          {data.insights.length === 0 ? <p className="text-base text-gray-500">{t('insights.nothingNoticed')}</p> : (
            <ul className="space-y-3">
              {data.insights.map((insight, index) => {
                const { text, icon } = sentence(insight);
                return <li key={index} className="flex items-center gap-3 text-base text-gray-900">{icon}<span>{text}</span></li>;
              })}
            </ul>
          )}
          <p className="mt-3 text-sm text-gray-500">{t('doseEmotion.disclaimer')}</p>
        </section>

        <div className="grid gap-4 lg:grid-cols-2">
          <Card title={t('insights.calendar.title')} subtitle={t('insights.tapHint')}>
            <div className="grid grid-cols-7 gap-1.5 text-center">
              {WEEKDAYS.map((weekday) => (
                <span key={weekday} className="pb-1 text-sm text-gray-500">{weekdayName(weekday, language, 'short')}</span>
              ))}
              {weeksOf(data.start, data.end).flat().map((iso, index) => {
                if (!iso) return <span key={`blank-${index}`} />;
                const entry = byDay.get(iso);
                const state = entry ? stateOf(entry) : 'none';
                return (
                  <button key={iso} type="button" onClick={() => setDay((old) => (old === iso ? null : iso))}
                    aria-pressed={day === iso} aria-label={dayText(iso)} title={dayText(iso)}
                    className={`flex h-11 flex-col items-center justify-center rounded-lg border text-xs transition-shadow hover:shadow-md ${
                      DAY_STYLE[state]} ${day === iso ? 'ring-2 ring-[#0057B8]' : ''}`}>
                    <span className="leading-none">{dateOf(iso).getDate()}</span>
                    {DAY_ICON[state]}
                  </button>
                );
              })}
            </div>
            <ul className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-sm text-gray-600">
              {(['all', 'missed', 'skipped'] as const).map((state) => (
                <li key={state} className="flex items-center gap-1.5">
                  <span className={`flex h-5 w-5 items-center justify-center rounded border ${DAY_STYLE[state]}`}>{DAY_ICON[state]}</span>
                  {t(`insights.calendar.legend.${state}`)}
                </li>
              ))}
            </ul>
            <Readout>{day ? dayText(day) : t('insights.calendar.hint')}</Readout>
          </Card>

          <Card title={t('insights.byWeekday.title')} subtitle={t('insights.byWeekday.subtitle')}>
            {totals.missed === 0 ? <p className="py-10 text-center text-base text-gray-500">{t('insights.byWeekday.none')}</p> : (
              <div className="h-64">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={missedRows} margin={{ top: 24, right: 4, left: 4, bottom: 0 }} barCategoryGap="25%">
                    <XAxis dataKey="label" tick={{ fill: '#52514e', fontSize: 14 }} tickLine={false} axisLine={{ stroke: GRAY }} interval={0} />
                    <Tooltip content={missedTooltip} cursor={{ fill: 'rgba(11,11,11,0.05)' }} />
                    <Bar dataKey="missed" maxBarSize={40} shape={missedShape} isAnimationActive={false}>
                      <LabelList dataKey="missed" position="top" fill={INK} fontSize={15} fontWeight={600} />
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </Card>
        </div>

        <Card title={t('insights.moodWeek.title')} subtitle={t('insights.tapHint')}>
          <div className="grid grid-cols-7 gap-1.5 sm:gap-3">
            {WEEKDAYS.map((weekday) => {
              const mood = moodOf(weekday);
              const selected = moodDay === weekday;
              return (
                <button key={weekday} type="button" onClick={() => setMoodDay((old) => (old === weekday ? null : weekday))}
                  aria-pressed={selected} aria-label={moodText(weekday)} title={moodText(weekday)}
                  className={`flex flex-col items-center gap-1 rounded-xl px-1 py-2 transition-shadow hover:shadow-md ${
                    selected ? 'ring-2 ring-[#0057B8]' : ''}`}>
                  <span className="text-sm text-gray-600">{weekdayName(weekday, language, 'short')}</span>
                  <span className={`flex h-11 w-11 items-center justify-center rounded-full text-2xl sm:h-14 sm:w-14 sm:text-3xl ${
                    mood ? MOOD_RING[mood] : 'bg-gray-50'}`} aria-hidden="true">{mood ? MOOD_FACE[mood] : '·'}</span>
                  <span className="text-xs text-gray-700 sm:text-sm">{mood ? t(`insights.moodName.${mood}`) : '—'}</span>
                </button>
              );
            })}
          </div>
          <Readout>{moodDay ? moodText(moodDay) : t('insights.moodWeek.hint')}</Readout>
        </Card>
      </div>
    );
  }

  return (
    <section id="insights" className="space-y-3" aria-labelledby="insights-title">
      <div className="px-1">
        <h3 id="insights-title" className="text-lg font-semibold text-gray-900">{t('insights.title')}</h3>
        <p className="text-sm text-gray-500">{t('insights.subtitle')}</p>
      </div>
      {filters}
      {body}
    </section>
  );
}
