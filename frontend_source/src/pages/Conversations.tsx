import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router-dom';
import ChatThread from '../components/ChatThread';
import ChatTimings from '../components/ChatTimings';
import MemoryPanel from '../components/MemoryPanel';
import Badge from '../components/ui/Badge';
import Button from '../components/ui/Button';
import Card from '../components/ui/Card';
import { ConfirmWindow } from '../components/ui/Dialog';
import { PageTitle, SectionTitle } from '../components/ui/Heading';
import Icon from '../components/ui/Icon';
import { Empty, Failed, Loading } from '../components/ui/States';
import { Choices } from '../components/ui/Steps';
import { useQuestion } from '../components/ui/useQuestion';
import { partOfHour } from '../lib/day-plan';
import { clockTime } from '../lib/doses';
import { getFaceSession } from '../lib/face-auth';
import { orGone } from '../lib/gone';
import { CHAT_MOOD_LOOK, chatMood } from '../lib/mood-look';
import {
  deleteConversation, fetchConversation, fetchConversationMetricsSummary, fetchConversations,
  type ConversationDetail, type ConversationMetricsSummary, type ConversationSummary,
} from '../lib/reachy-api';
import { isoDate } from '../lib/scan';

/** Few at a time: on a phone the chat that is open stands right under them. */
const PAGE_SIZE = 4;
const POLL_MS = 3000;
// With nothing live, the first page still looks for a check-in that has just started, but slowly.
const IDLE_POLL_MS = 15000;
// The robot ends a check-in within 5 minutes (CHECKIN_MAX). One still open long after that was never closed
// (robot crash, power or network loss), and nothing on the server closes it, so it is no longer live.
const LIVE_WINDOW_MS = 15 * 60_000;
const TIMING_DAYS = 7;

const onVisibilityChange = (notify: () => void) => {
  document.addEventListener('visibilitychange', notify);
  return () => document.removeEventListener('visibilitychange', notify);
};
const pageVisible = () => document.visibilityState === 'visible';

/** Runs `tick` every `intervalMs` while `active` and the tab is visible. A slow tick delays the next one instead of overlapping it. */
function usePolling(tick: () => Promise<void>, active: boolean, intervalMs = POLL_MS) {
  const visible = useSyncExternalStore(onVisibilityChange, pageVisible);
  useEffect(() => {
    if (!active || !visible) return;
    let stopped = false;
    let timer = 0;
    const run = async () => {
      try { await tick(); } catch { /* the next tick tries again */ }
      if (!stopped) timer = window.setTimeout(run, intervalMs);
    };
    timer = window.setTimeout(run, intervalMs);
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [tick, active, visible, intervalMs]);
}

/** Not ended, and started recently enough that the robot can still be talking (`now` = when the list was fetched). */
const isLive = (conversation: { started_at: string; ended_at: string | null }, now: number) =>
  conversation.ended_at === null && now - Date.parse(conversation.started_at) < LIVE_WINDOW_MS;

/** One chat of the list: when it was, what it was about, its mood. The one that is open is white with a green edge. */
function ChatCard({ item, live, open, busy, onOpen }: {
  item: ConversationSummary; live: boolean; open: boolean; busy: boolean; onOpen: () => void;
}) {
  const { t, i18n } = useTranslation();
  const { mood, fromTurns } = chatMood(item);
  const started = new Date(item.started_at);
  const yesterday = new Date();
  yesterday.setDate(yesterday.getDate() - 1);
  const day = isoDate(started) === isoDate(new Date()) ? t('conversations.today')
    : isoDate(started) === isoDate(yesterday) ? t('conversations.yesterday')
      : started.toLocaleDateString(i18n.language, { month: 'short', day: 'numeric', weekday: 'short' });
  const part = partOfHour(started.getHours());
  const name = getFaceSession()?.name || t('conversations.you');
  const words = item.summary || (item.first_words && t('conversations.said', { name, words: item.first_words }))
    || t(live ? 'conversations.inProgress' : 'conversations.noAnswer');
  return (
    <Card as="button" tight soft={!open} edge={open ? 'now' : 'none'} aria-pressed={open} aria-busy={busy} onClick={onOpen}>
      <span className="flex w-full flex-wrap items-baseline justify-between gap-x-gutter-sm">
        {/* Late in the evening is the evening here: "bedtime" is for medicines */}
        <span className="font-title text-title-md text-on-surface">
          {t('conversations.when', { day, part: t(`today.parts.${part === 'bedtime' ? 'evening' : part}`) })}
        </span>
        <span className="flex items-center gap-gutter-xs font-label text-label-sm tabular-nums text-primary">
          {busy && <Icon name="progress_activity" className="animate-spin" />}{clockTime(item.started_at)}
        </span>
      </span>
      <span className="font-body text-body-md text-on-surface-variant [overflow-wrap:anywhere]">{words}</span>
      <span className="flex items-start gap-gutter-sm pt-gutter-xs font-label text-label-sm text-on-surface-variant">
        <Icon name={CHAT_MOOD_LOOK[mood].icon} className="mt-[0.0625rem] text-title-md" />
        <span className="min-w-0">
          {[t(`conversations.mood.${mood}`), fromTurns && t('conversations.moodFromTurns'), item.patient_turns > 0 && t('conversations.turns', { count: item.patient_turns })].filter(Boolean).join(' · ')}
        </span>
      </span>
      {item.risk_flag && <Badge small tone="look" icon="warning" className="mt-gutter-xs self-start">{t('conversations.safetyAlert')}</Badge>}
    </Card>
  );
}

/** The chats, the newest first, and the one that is open beside them (under them on a phone). */
function Chats() {
  const { t } = useTranslation();
  const [items, setItems] = useState<ConversationSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [chosen, setChosen] = useState<string | null>(null);
  const [open, setOpen] = useState<ConversationDetail | null>(null);
  const [openFailed, setOpenFailed] = useState(false);
  const deleting = useQuestion<string>();
  const [timings, setTimings] = useState<ConversationMetricsSummary | null>(null);
  const [timingsVersion, setTimingsVersion] = useState(0);
  // When the list on screen was fetched: the clock that live checks use, so render stays pure.
  const [checkedAt, setCheckedAt] = useState(0);
  const listRequest = useRef(0);
  const openRequest = useRef(0);
  const chosenNow = useRef<string | null>(null);
  const wasLive = useRef(false);
  /** What the person pressed for, brought into view once everything is there: a chat, or the next four of the list (on a
   *  phone the first of them would be above the screen). */
  const jump = useRef<'chat' | 'list' | null>(null);
  const turned = useRef(false);
  const list = useRef<HTMLElement>(null);
  const thread = useRef<HTMLDivElement>(null);
  const title = useRef<HTMLHeadingElement>(null);

  const show = useCallback(async (id: string | null, to: 'chat' | 'list' | null = null) => {
    const request = ++openRequest.current;
    chosenNow.current = id;
    jump.current = to;
    setChosen(id);
    setOpenFailed(false);
    const detail = id ? await fetchConversation(id).catch(() => null) : null;
    if (request !== openRequest.current) return;   // another one was pressed meanwhile
    setOpen(detail);
    setOpenFailed(id !== null && detail === null);
  }, []);

  useEffect(() => {
    const chat = jump.current === 'chat';
    const box = chat ? thread.current : list.current;
    if (!jump.current || !box || (!open && !openFailed)) return;
    jump.current = null;
    if (chat) title.current?.focus({ preventScroll: true });
    const { top } = box.getBoundingClientRect();
    const bar = parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop);   // what lies above it is under the top bar
    if (top < bar || (chat && top > window.innerHeight / 3)) box.scrollIntoView({ block: 'start' });
  }, [open, openFailed]);

  // quiet = a background refresh: no spinner, and a failure keeps the list on screen.
  const load = useCallback(async (quiet = false) => {
    const request = ++listRequest.current;
    if (!quiet) {
      setLoading(true);
      setFailed(false);
    }
    const page = await fetchConversations(PAGE_SIZE, offset).catch(() => null);
    // A refresh still in flight from before a page change must not overwrite the newer page.
    if (request !== listRequest.current) return;
    if (!page) {
      if (quiet) return;
      setItems([]);
      setFailed(true);
    } else if (page.items.length === 0 && offset > 0) {   // the last chat of this page was deleted
      setOffset(Math.max(0, offset - PAGE_SIZE));
      return;
    } else {
      const now = Date.now();
      setFailed(false);
      setItems(page.items);
      setTotal(page.total);
      setCheckedAt(now);
      // The last live conversation just ended: its timings are complete, so refresh the summary.
      const liveNow = page.items.some((item) => isLive(item, now));
      if (wasLive.current && !liveNow) setTimingsVersion((version) => version + 1);
      wasLive.current = liveNow;
      // The newest one of the page stands open until another one is pressed
      if (!quiet || chosenNow.current === null) void show(page.items[0]?.id ?? null, turned.current ? 'list' : null);
      turned.current = false;
    }
    setLoading(false);
  }, [offset, show]);

  useEffect(() => { void load(); }, [load]);

  // Live update: poll the list every 3 s while a listed conversation is still going, and the open transcript
  // while it is. With nothing live, the first page is still re-read slowly so a new check-in shows up.
  const live = items.some((item) => isLive(item, checkedAt));
  const refreshList = useCallback(() => load(true), [load]);
  usePolling(refreshList, !loading && (live || offset === 0), live ? POLL_MS : IDLE_POLL_MS);

  const liveId = open && isLive(open, checkedAt) ? open.id : null;
  const refreshOpen = useCallback(async () => {
    if (!liveId) return;
    const detail = await fetchConversation(liveId);
    setOpen((current) => (current?.id === liveId ? detail : current));
  }, [liveId]);
  usePolling(refreshOpen, liveId !== null);

  // Timings load on mount, then again when the last live conversation ends or one is deleted. A live
  // conversation does not hold them back; only a newer request (or leaving the page) discards an answer.
  useEffect(() => {
    let current = true;
    fetchConversationMetricsSummary(TIMING_DAYS)
      .then((summary) => { if (current) setTimings(summary); })
      .catch(() => { /* keep what is shown; the next refresh tries again */ });
    return () => { current = false; };
  }, [timingsVersion]);

  const turnTo = (next: number) => {
    turned.current = true;
    setOffset(next);
  };

  const remove = async (id: string) => {
    if (await deleting.send(() => deleteConversation(id).catch(orGone).then(() => true)) !== 'done') return;
    void load(chosenNow.current !== id);   // somebody reading another chat goes on reading it
    setTimingsVersion((version) => version + 1);
  };

  let body: ReactNode;
  if (failed) body = <Failed title={t('conversations.loadFailed')} onRetry={() => void load()}>{t('conversations.loadFailedHelp')}</Failed>;
  else if (items.length === 0) {
    body = loading ? <Loading title={t('conversations.loading')}>{t('conversations.loadingHelp')}</Loading> : (
      <Empty icon="chat_bubble" title={t('conversations.empty')} action={<Button look="filled" to="/dashboard">{t('conversations.emptyAction')}</Button>}>
        {t('conversations.emptyHelp')}
      </Empty>
    );
  } else {
    body = (
      <div className="grid grid-cols-1 items-start gap-gutter-lg lg:grid-cols-12">
        <section ref={list} aria-labelledby="chats-title" className="flex min-w-0 flex-col gap-gutter-sm lg:col-span-5">
          <SectionTitle id="chats-title">{t(offset === 0 ? 'conversations.latest' : 'conversations.earlier')}</SectionTitle>
          {items.map((item) => (
            <ChatCard key={item.id} item={item} live={isLive(item, checkedAt)} open={chosen === item.id}
              busy={chosen === item.id && open?.id !== item.id && !openFailed} onOpen={() => void show(item.id, 'chat')} />
          ))}
          {total > PAGE_SIZE && (
            <div className="flex flex-wrap gap-gutter-sm pt-gutter-xs">
              {offset > 0 && (
                <Button icon="chevron_left" disabled={loading} onClick={() => turnTo(Math.max(0, offset - PAGE_SIZE))} className="flex-1">{t('conversations.newer')}</Button>
              )}
              {offset + items.length < total && (
                <Button end="chevron_right" disabled={loading} onClick={() => turnTo(offset + PAGE_SIZE)} className="flex-1">{t('conversations.older')}</Button>
              )}
            </div>
          )}
        </section>
        <div ref={thread} className="min-w-0 lg:col-span-7">
          {openFailed ? <Failed title={t('conversations.openFailed')} onRetry={() => void show(chosen, 'chat')} />
            : open && open.id === chosen ? (
              <ChatThread key={open.id} chat={open} turnMood={items.find((item) => item.id === open.id)?.turn_mood} live={open.id === liveId} title={title}
                onDelete={() => deleting.ask(open.id)} />
            ) : <Loading />}
        </div>
      </div>
    );
  }

  return (
    <>
      {body}
      {timings && <ChatTimings summary={timings} />}
      {deleting.about && (
        <ConfirmWindow danger question={deleting} title={t('conversations.deleteConfirm')} yes={t('conversations.deleteYes')} no={t('conversations.keep')}
          failed={t('conversations.deleteFailed')} onYes={() => void remove(deleting.about!)}>{t('conversations.deleteHelp')}</ConfirmWindow>
      )}
    </>
  );
}

/** What 小慈 and the patient talked about, and what 小慈 remembers of it. */
export default function Conversations() {
  const { t } = useTranslation();
  const [params, setParams] = useSearchParams();
  const view = params.get('view') === 'memory' ? 'memory' : 'chats';
  return (
    <div className="flex flex-col gap-section">
      <div className="flex flex-col gap-gutter-md">
        <PageTitle>{t('conversations.title')}</PageTitle>
        <Choices pill label={t('conversations.title')} value={view}
          options={[{ value: 'chats', label: t('conversations.chats'), icon: 'forum' }, { value: 'memory', label: t('conversations.memories'), icon: 'psychology' }]}
          onChange={(next) => setParams(next === 'memory' ? { view: 'memory' } : {}, { replace: true })} />
      </div>
      {view === 'chats' ? <Chats /> : <MemoryPanel />}
    </div>
  );
}
