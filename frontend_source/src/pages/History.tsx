import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import InsightsPanel from '../components/InsightsPanel';
import MoodRecords from '../components/MoodRecords';
import RecordCalendar, { MarkWords, RecordStrip } from '../components/RecordCalendar';
import RecordDay from '../components/RecordDay';
import RecordWeek from '../components/RecordWeek';
import Button from '../components/ui/Button';
import Card, { Fact } from '../components/ui/Card';
import { TextField } from '../components/ui/Field';
import FoldCard from '../components/ui/FoldCard';
import { PageTitle } from '../components/ui/Heading';
import { Failed, Loading } from '../components/ui/States';
import { Choices } from '../components/ui/Steps';
import { getFaceAuthHeaders } from '../lib/face-auth';
import { dateOf, everyDay } from '../lib/record';
import { recordSentence, wholePercent, type Summary } from '../lib/record-words';
import { isoDate } from '../lib/scan';

type Range = '7' | '30' | 'custom';

function daysAgo(days: number): string {
  const date = new Date();
  date.setDate(date.getDate() - days);
  return isoDate(date);
}

/** One of the two numbers beside the percentage. */
function Figure({ label, value, look = false }: { label: string; value: string; look?: boolean }) {
  return (
    <div className="flex flex-col rounded-lg border border-outline-variant/40 bg-surface-container-lowest px-gutter-md py-gutter-sm">
      <span className="font-label text-label-sm text-on-surface-variant">{label}</span>
      <span className={`font-display text-title-lg tabular-nums ${look ? 'text-secondary' : 'text-primary'}`}>{value}</span>
    </div>
  );
}

/** "Did the medicines go well lately?": one sentence, the last seven days with their numbers, and what was taken on them.
 *  The seven days open to a month or to dates of one's own, where one day is shown at a time. */
export default function History() {
  const { t, i18n } = useTranslation();
  const [range, setRange] = useState<Range>('7');
  const [customStart, setCustomStart] = useState(daysAgo(29));
  const [customEnd, setCustomEnd] = useState(isoDate(new Date()));
  const [choosing, setChoosing] = useState(false);
  const [loaded, setLoaded] = useState<{ start: string; end: string; range: Range; summary: Summary } | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [day, setDay] = useState<string | null>(null);

  const today = isoDate(new Date());
  const start = range === 'custom' ? customStart : daysAgo(Number(range) - 1);
  const end = range === 'custom' ? customEnd : today;
  const validRange = !!start && !!end && start <= end;

  useEffect(() => {
    if (!validRange) return;
    let active = true;
    fetch(`/api/history/summary?start=${start}&end=${end}`, { headers: getFaceAuthHeaders() })
      .then((response) => (response.ok ? response.json() : Promise.reject(new Error(String(response.status)))))
      .then((summary: Summary) => { if (active) { setLoaded({ start, end, range, summary }); setFailed(false); } })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [start, end, range, validRange, attempt]);

  if (failed || !loaded) {
    return (
      <div className="mx-auto flex max-w-xl flex-col gap-section">
        <PageTitle>{t('menu.history')}</PageTitle>
        {failed ? <Failed title={t('home.unknown')} onRetry={() => { setFailed(false); setAttempt((n) => n + 1); }} /> : <Loading />}
      </div>
    );
  }

  const { summary } = loaded;
  const week = loaded.range === '7';
  const ofToday = summary.days.find((counts) => counts.day === today);
  // The server's streak counts today once everything due so far is taken; here only days that are over count.
  const streak = summary.streak_days - (ofToday && ofToday.taken > 0 && ofToday.taken === ofToday.due ? 1 : 0);
  const days = everyDay(loaded.start, loaded.end);
  const shortDate = (iso: string) => dateOf(iso).toLocaleDateString(i18n.language, { month: 'short', day: 'numeric' });
  const loading = loaded.start !== start || loaded.end !== end;
  const dates = t('record.dates', { start: shortDate(loaded.start), end: shortDate(loaded.end) });

  const choose = (next: Range) => {
    setRange(next);
    setDay(null);
    if (next !== 'custom') setChoosing(false);
  };

  return (
    <div className="mx-auto flex max-w-xl flex-col gap-section lg:max-w-none">
      <div className="flex flex-col gap-gutter-sm">
        <PageTitle help={recordSentence(summary, loaded.end, today, t)}>{t('menu.history')}</PageTitle>
        {!!ofToday?.missed && <Fact icon="schedule" look>{t('record.lateTodayCount', { count: ofToday.missed })}</Fact>}
      </div>

      <div className="flex flex-col gap-section lg:grid lg:grid-cols-2 lg:items-start lg:gap-x-gutter-lg">
        <Card soft aria-labelledby="record-days" aria-busy={loading && validRange} className={`transition-opacity low:gap-gutter-sm ${loading && validRange ? 'opacity-60' : ''}`}>
          <div className="flex flex-wrap items-center justify-between gap-gutter-md low:gap-gutter-sm">
            <div className="flex flex-col gap-gutter-xs">
              <h2 id="record-days" className="font-label text-label-md text-on-surface-variant">
                {summary.due === 0 ? week ? t('history.last7') : dates
                  : week ? t('record.rate7') : loaded.range === '30' ? t('record.rate30') : t('record.rateDates', { dates })}
              </h2>
              {summary.due > 0 && (
                <p className="flex flex-wrap items-baseline gap-x-gutter-sm">
                  <span className="font-display text-display-lg tabular-nums text-primary">{wholePercent(summary.adherence)}%</span>{' '}
                  <span className="font-body text-body-md tabular-nums text-on-surface-variant">{t('record.takenOf', { taken: summary.taken, due: summary.due })}</span>
                </p>
              )}
            </div>
            {summary.due > 0 && (
              <div className="flex flex-wrap gap-gutter-sm">
                <Figure label={t('record.streak')} value={t('record.days', { count: streak })} />
                <Figure label={t('record.missed')} value={t('record.times', { count: summary.missed })} look={summary.missed > 0} />
              </div>
            )}
          </div>

          {week ? (
            <>
              <RecordStrip start={loaded.start} end={loaded.end} today={today} days={summary.days} chosen={day} onChoose={(iso) => setDay(iso === day ? null : iso)} />
              <MarkWords days={summary.days} today={today} brief />
            </>
          ) : (
            <>
              <div className="flex flex-col gap-gutter-sm">
                <div className="flex flex-wrap items-center justify-between gap-x-gutter-sm">
                  {loaded.range === '30' && summary.due > 0 && <p className="font-label text-label-md text-on-surface">{dates}</p>}
                  <Button look="link" end={choosing ? 'expand_less' : 'expand_more'} onClick={() => setChoosing(!choosing)} aria-expanded={choosing}
                    aria-controls="record-dates" className="-mx-gutter-sm">{t('record.otherDates')}</Button>
                </div>
                {choosing && (
                  <div id="record-dates" className="flex flex-col gap-gutter-md">
                    <Choices white label={t('record.otherDates')} value={range} onChange={choose}
                      options={[{ value: '30', label: t('history.last30') }, { value: 'custom', label: t('history.custom') }]} />
                    {range === 'custom' && (
                      <div className="grid gap-gutter-sm sm:grid-cols-2 lg:grid-cols-1">
                        <TextField type="date" label={t('history.from')} value={customStart} max={customEnd}
                          onChange={(event) => { setCustomStart(event.target.value); setDay(null); }} />
                        <TextField type="date" label={t('history.to')} value={customEnd} min={customStart} max={today}
                          onChange={(event) => { setCustomEnd(event.target.value); setDay(null); }} />
                      </div>
                    )}
                  </div>
                )}
                <p className="font-body text-body-md text-on-surface-variant">{t('record.tapDay')}</p>
              </div>
              <RecordCalendar start={loaded.start} end={loaded.end} today={today} days={summary.days} chosen={day} onChoose={setDay} />
            </>
          )}
          <Button icon="calendar_month" onClick={() => choose(range === '7' ? '30' : '7')} className="w-full">
            {t(range === '7' ? 'record.month' : 'record.week')}
          </Button>
        </Card>

        <div className="flex min-w-0 flex-col gap-section">
          {day ? (
            <RecordDay day={day} counts={summary.days.find((counts) => counts.day === day)} onChoose={setDay} onClose={week ? () => setDay(null) : undefined}
              previous={days.filter((other) => other < day).pop() ?? null} next={days.find((other) => other > day) ?? null} />
          ) : week && <RecordWeek start={loaded.start} end={loaded.end} />}
          <div className="flex flex-col gap-gutter-sm">
            <FoldCard fresh icon="bar_chart" title={t('record.patterns')}><InsightsPanel /></FoldCard>
            <FoldCard fresh icon="sentiment_satisfied" title={t('record.moods')}><MoodRecords /></FoldCard>
          </div>
        </div>
      </div>
    </div>
  );
}
