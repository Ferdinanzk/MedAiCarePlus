import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router-dom';
import MoodCamera, { type CameraMood } from '../components/MoodCamera';
import MoodReadings from '../components/MoodReadings';
import Badge from '../components/ui/Badge';
import Button from '../components/ui/Button';
import Card, { Fact } from '../components/ui/Card';
import Disc from '../components/ui/Disc';
import { Field } from '../components/ui/Field';
import { PageTitle, SectionTitle } from '../components/ui/Heading';
import Icon from '../components/ui/Icon';
import { INPUT } from '../components/ui/input';
import Notice from '../components/ui/Notice';
import { useSettled } from '../hooks/useSettled';
import { useStillHere } from '../hooks/useStillHere';
import { fetchConsentStatus } from '../lib/consent-api';
import { fetchMedicationEmotions, type EmotionClass } from '../lib/dose-emotion';
import { getFaceAuthHeaders } from '../lib/face-auth';
import { moodDays, moodOf, moodOfDay, moodSummary, recentDays, type EmotionRecord, type MoodDay } from '../lib/mood-days';
import { moodLook } from '../lib/mood-look';
import { isoDate } from '../lib/scan';

/** The moods somebody can choose, by the server's names, each with the score stored when no camera gave one. */
const MOODS = [
  ['Happy', 0.9], ['Neutral', 0.5], ['Sad', 0.25], ['Fear', 0.35], ['Angry', 0.1], ['Disgust', 0.2], ['Surprise', 0.75],
] as const;
/** Days like these get a kind word about talking to somebody. */
const LOW = ['sad', 'fear', 'angry'];

const readRecords = async (): Promise<EmotionRecord[]> => {
  const response = await fetch('/api/emotion/history', { headers: getFaceAuthHeaders() });
  if (!response.ok) throw new Error('request_failed');
  return response.json();
};
const readDoses = () => fetchMedicationEmotions(20);

type List<T> = T[] | 'loading' | 'failed';

/** A list that loads by itself, whatever happens to the others; only the newest answer counts. */
function useList<T>(read: () => Promise<T[]>) {
  const [list, setList] = useState<List<T>>('loading');
  const asked = useRef(0);
  const load = useCallback(async () => {
    const request = ++asked.current;
    const answer = await read().catch((): List<T> => 'failed');
    if (request === asked.current) setList(answer);
  }, [read]);
  useEffect(() => {
    const timer = window.setTimeout(() => { void load(); }, 0);
    return () => window.clearTimeout(timer);
  }, [load]);
  return { list, load, again: () => { setList('loading'); void load(); } };
}

/** How has the mood been lately? One sentence, a face for each day, and a way to note how today feels. Choosing, the
 *  camera and the note each have a screen of their own (?view=, so the phone's back key goes one back). */
export default function Emotion() {
  const { t, i18n } = useTranslation();
  const [params, setParams] = useSearchParams();
  const recordList = useList(readRecords);
  const doseList = useList(readDoses);
  /** 小慈's camera consent was given once and taken back. */
  const [cameraOff, setCameraOff] = useState(false);
  const [chosen, setChosen] = useState<CameraMood | null>(null);
  const [note, setNote] = useState('');
  const [saving, setSaving] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);
  /** How the last note went; 'failed' only when the answer came after the person had left that screen. */
  const [saved, setSaved] = useState<'saved' | 'savedLow' | 'saveFailed' | null>(null);

  useEffect(() => {
    fetchConsentStatus().then(status => setCameraOff(status.scopes?.robot_camera?.granted === false)).catch(() => undefined);
  }, []);

  const wanted = params.get('view');
  const view = wanted === 'choose' || wanted === 'camera' || (wanted === 'note' && chosen) ? wanted : null;
  useEffect(() => { window.scrollTo(0, 0); }, [view]);
  // After a reload no mood is chosen any more: the days are shown, and the address says so too
  useEffect(() => { if (wanted && !view) setParams({}, { replace: true }); }, [wanted, view, setParams]);
  const stillHere = useStillHere(view ?? 'days');
  // "Save" can come up under the mood that was pressed
  const settled = useSettled(view ?? 'days');

  const keep = (mood: CameraMood) => {
    setChosen(mood);
    setSaveFailed(false);
    setParams({ view: 'note' });
  };

  const submit = async () => {
    if (!chosen) return;
    const here = stillHere();
    setSaving(true);
    setSaveFailed(false);
    const score = chosen.emotion_score ?? MOODS.find(([type]) => type === chosen.emotion_type)?.[1] ?? 0.5;
    const response = await fetch('/api/emotion/log', {
      method: 'POST',
      headers: { ...getFaceAuthHeaders(), 'Content-Type': 'application/json' },
      body: JSON.stringify({ emotion_type: chosen.emotion_type, emotion_score: score, note: note || '' }),
    }).catch(() => null);
    setSaving(false);
    if (!response?.ok) {
      if (here()) setSaveFailed(true);
      else setSaved('saveFailed');
      return;
    }
    setSaved(chosen.emotion_type === 'Sad' || chosen.emotion_type === 'Angry' ? 'savedLow' : 'saved');
    void recordList.load();
    if (!here()) return;
    setChosen(null);
    setNote('');
    setParams({}, { replace: true });
  };

  if (view) {
    const mood = chosen && moodOf(chosen.emotion_type);
    return (
      <div className={`mx-auto flex max-w-xl flex-col gap-gutter-lg ${view === 'camera' ? 'low:max-w-4xl' : ''}`}>
        <PageTitle>{t(`emotion.${view}Title`)}</PageTitle>
        {view === 'choose' && (
          <>
            <ul className="grid grid-cols-2 gap-gutter-sm lg:grid-cols-4">
              {MOODS.map(([type]) => (
                <li key={type} className="flex min-w-0 last:col-span-2">
                  <Card as="button" tight className="items-center" onClick={() => keep({ emotion_type: type })}>
                    <Disc {...moodLook(moodOf(type))} size="lg" face />
                    <span className="max-w-full text-center font-title text-title-md text-on-surface [overflow-wrap:anywhere]">{t(`emotion.${moodOf(type)}`)}</span>
                  </Card>
                </li>
              ))}
            </ul>
            <Button icon="photo_camera" onClick={() => setParams({ view: 'camera' })}>{t('emotion.useCamera')}</Button>
          </>
        )}
        {view === 'camera' && <MoodCamera onKeep={keep} />}
        {view === 'note' && mood && (
          <Card raised>
            <div className="flex flex-wrap items-center gap-gutter-md">
              <Disc {...moodLook(mood)} size="lg" face />
              <p className="font-headline text-headline-md text-on-surface">{t(`emotion.${mood}`)}</p>
            </div>
            <Field label={t('emotion.note')}>
              {control => <textarea {...control} value={note} onChange={event => setNote(event.target.value)} rows={3} className={INPUT} />}
            </Field>
            {saveFailed && <Notice role="alert" icon="error" tone="error">{t('emotion.saveFailed')}</Notice>}
            <Button look="filled" icon="check_circle" busy={saving} asleep={!settled} onClick={() => void submit()}>{t('emotion.save')}</Button>
          </Card>
        )}
      </div>
    );
  }

  const records = Array.isArray(recordList.list) ? recordList.list : [];
  const doses = Array.isArray(doseList.list) ? doseList.list : [];
  const loading = recordList.list === 'loading' || doseList.list === 'loading';
  const missing = [recordList, doseList].filter(({ list }) => list === 'failed');
  const complete = !loading && missing.length === 0;
  const days = recentDays(moodDays(records, doses));
  const summary = moodSummary(days);
  const sentence = () => {
    if (summary.kind === 'none') return t('emotion.none');
    if (summary.kind === 'few') return t('emotion.few', { count: summary.count });
    const start = summary.kind === 'mixed' ? t('emotion.mixed') : t(`emotion.mostly.${summary.mood}`);
    return `${start}${summary.sad > 0 ? t('emotion.sadDays', { count: summary.sad }) : ''}${t('emotion.stop')}`;
  };

  const today = isoDate(new Date());
  const dayName = ({ day }: MoodDay) => {
    if (day === today) return t('emotion.today');
    const [year, month, date] = day.split('-').map(Number);
    return new Date(year, month - 1, date).toLocaleDateString(i18n.language, { month: 'short', day: 'numeric', weekday: 'short' });
  };

  const list = (moods: EmotionClass[]) => moods.map(mood => t(`emotion.${mood}`)).join(t('emotion.comma'));
  // What somebody noted comes first and says so; what the camera and the voice suggested follows.
  const besides = ({ said, looked }: MoodDay) => {
    const others = (said.length > 0 ? said : looked).slice(1);
    return [others.length > 0 ? t('emotion.also', { moods: list(others) }) : '',
      said.length > 0 && looked.length > 0 ? t('emotion.looked', { moods: list(looked) }) : ''].filter(Boolean).join(t('emotion.then'));
  };

  // The sentence about how it has been needs both lists. Without one of them the page says which part is missing.
  let headline: ReactNode;
  if (loading) {
    headline = (
      <p role="status" className="flex min-h-[60px] items-center gap-gutter-sm font-body text-body-lg text-on-surface-variant">
        <Icon name="progress_activity" className="animate-spin text-headline-md text-primary" />{t('common.loading')}
      </p>
    );
  } else if (missing.length > 0) {
    headline = (
      <>
        <div className="flex items-start gap-gutter-sm">
          <Icon name="cloud_off" className="mt-[0.1875rem] text-headline-md text-error" />
          <p role="alert" className="min-w-0 font-headline text-headline-md text-on-surface">
            {t(missing.length > 1 ? 'emotion.unread' : recordList.list === 'failed' ? 'emotion.unreadNotes' : 'emotion.unreadDoses')}
          </p>
        </div>
        {missing.length === 1 && <p className="font-body text-body-lg text-on-surface-variant">{t(days.length > 0 ? 'emotion.onlyPart' : 'emotion.restEmpty')}</p>}
        <Button icon="refresh" onClick={() => missing.forEach(({ again }) => again())}>{t('home.tryAgain')}</Button>
      </>
    );
  } else {
    headline = (
      <>
        <p className="font-headline text-headline-md text-pretty text-on-surface">{sentence()}</p>
        {days.length === 0 && <p className="font-body text-body-lg text-on-surface-variant">{t(cameraOff ? 'emotion.noneCameraOff' : 'emotion.noneHelp')}</p>}
      </>
    );
  }

  return (
    <div className="flex flex-col gap-section">
      <PageTitle>{t('emotion.title')}</PageTitle>
      {saved && (
        <Notice role={saved === 'saveFailed' ? 'alert' : 'status'} icon={saved === 'saveFailed' ? 'error' : 'check_circle'} tone={saved === 'saveFailed' ? 'error' : 'fine'}>
          {t(`emotion.${saved}`)}
        </Notice>
      )}
      {/* On a wide screen the days stand beside the sentence, every reading under it */}
      <div className="grid grid-cols-1 items-start gap-section lg:grid-cols-2 lg:grid-rows-[auto_1fr] lg:gap-x-gutter-lg">
        <Card raised className="min-w-0">
          {headline}
          {/* Beside every low day that is shown, whatever else could not be read */}
          {days.some(day => [moodOfDay(day), ...day.said].some(mood => LOW.includes(mood))) && (
            <p className="font-body text-body-lg text-on-surface-variant">{t('emotion.talk')}</p>
          )}
          <Button look="filled" icon="edit_note" onClick={() => { setSaved(null); setChosen(null); setParams({ view: 'choose' }); }}>{t('emotion.noteToday')}</Button>
          {(complete || days.length > 0) && (
            <Fact icon="info"><span className="text-on-surface-variant">{t(days.some(day => day.said.length > 0) ? 'emotion.disclaimerNoted' : 'emotion.disclaimer')}</span></Fact>
          )}
        </Card>
        {days.length > 0 && (
          <section aria-labelledby="days-title" className="flex min-w-0 flex-col gap-gutter-sm lg:col-start-2 lg:row-span-2 lg:row-start-1">
            <SectionTitle id="days-title">{t('emotion.byDay')}</SectionTitle>
            <ul aria-labelledby="days-title" className="divide-y divide-outline-variant/40 rounded-xl border border-outline-variant/50 bg-surface-container-lowest px-gutter-md shadow-sm">
              {days.map(day => (
                <li key={day.day} className="flex flex-wrap items-center gap-x-gutter-md gap-y-gutter-xs py-gutter-sm">
                  <Disc {...moodLook(moodOfDay(day))} face />
                  <div className="min-w-0 flex-[1_1_11rem]">
                    <div className="flex flex-wrap items-center justify-between gap-x-gutter-sm">
                      <p>
                        <span className="block font-label text-label-sm text-on-surface-variant">{dayName(day)}</span>
                        <span className="block font-title text-title-md text-on-surface">{t(`emotion.${moodOfDay(day)}`)}</span>
                      </p>
                      {day.said.length > 0 && <Badge small tone="quiet" icon="edit_note">{t('emotion.own')}</Badge>}
                    </div>
                    {besides(day) && <p className="font-body text-body-md text-on-surface-variant">{besides(day)}</p>}
                  </div>
                </li>
              ))}
            </ul>
          </section>
        )}
        <div className="flex min-w-0 flex-col gap-gutter-md empty:hidden lg:col-start-1">
          {cameraOff && complete && (
            <Notice icon="videocam_off" action={<Button look="link" to="/settings/robot" end="chevron_right">{t('family.goToSettings')}</Button>}>{t('emotion.cameraOff')}</Notice>
          )}
          {doses.length + records.length > 0 && <MoodReadings doses={doses} records={records} />}
        </div>
      </div>
    </div>
  );
}
