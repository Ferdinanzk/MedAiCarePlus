import { useCallback, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import LegalDocument from './LegalDocument';
import { formatSince } from './LinePausedBanner';
import DoseResetButton from './DoseResetButton';
import Badge from './ui/Badge';
import Button from './ui/Button';
import Card, { Panel } from './ui/Card';
import { TextField } from './ui/Field';
import FoldCard from './ui/FoldCard';
import FormEnd from './ui/FormEnd';
import { SectionTitle } from './ui/Heading';
import Icon from './ui/Icon';
import Notice from './ui/Notice';
import SwitchRow, { Switches } from './ui/SwitchRow';
import Xiaoci from './ui/Xiaoci';
import { useConfirm } from './ui/useConfirm';
import { fetchConsentStatus, fetchLegal, legalLanguage, postConsent, type LegalResponse } from '../lib/consent-api';
import { clockTime, doseRefusal, dueDose, hasReplyFor, nextDose, notDueYet, refusalMessage, rememberRefusal } from '../lib/doses';
import { deleteAllMemory } from '../lib/memory-api';
import { fetchOverdoseProtection, notifyApi } from '../lib/notify-api';
import { useMenuAway } from '../hooks/useMenuAway';
import { ApiError, endCheckin, endDemoDose, fetchReachyStatus, fetchTodayDoses, pairReachy, queueReachyTask, startCheckin, startDemoDose, unpairReachy, updateReachySettings, type ReachyStatus, type RobotCamera } from '../lib/reachy-api';

const CHECKIN_SCOPES = ['robot_microphone', 'cloud_voice', 'conversation_analysis', 'safety_alerts'];
/** Camera states the robot's watchdog reports when it gets no frames (robot app 0.7.0+). */
const CAMERA_PROBLEMS: RobotCamera['state'][] = ['stalled', 'recovering', 'unavailable'];
/** After a microphone press the robot did not apply at once (quick fix 9: mic_applied false), the card reads the status
 *  again every MIC_REREAD_MS, at most MIC_REREADS times (60 s), while the switch and the robot's reported volume
 *  disagree: the robot applies the switch at its next heartbeat and reports the new volume at the one after. Each
 *  heartbeat waits 10 s and then up to about 2 s for each daemon call, so a slow robot takes close to 40 s (review of
 *  quick fix 8). */
const MIC_REREAD_MS = 3000;
const MIC_REREADS = 20;
/** How long "Applied on the robot" stays after the robot applied a microphone press at once (quick fix 9). */
const MIC_APPLIED_MS = 4000;
/** While the card is open on a visible page and a robot is paired, it reads the status again this long after the last
 *  status it got, so "End conversation" shows for a chat that starts meanwhile ("Talk to Reachy now" only queues it)
 *  and goes once the chat has ended, by itself (a goodbye, rest) or after a press. */
const STATUS_REREAD_MS = 10_000;
/** How long the card waits for Kebbi to use the key it was handed: the bridge stops (15 s at most), starts again and
 *  sends its first heartbeat. */
const KEBBI_WAIT_MS = 60_000;
const KEBBI_REREAD_MS = 2000;
const KEBBI_DEVICE = 'kebbi_device';
type KebbiNotice = 'Wait' | 'Done' | 'NoLaptop' | 'Medicine' | 'Failed';
const pause = (ms: number) => new Promise<null>(resolve => window.setTimeout(resolve, ms, null));
/** An End conversation press: the chat it was about, and how it stands (on its way, so the button itself says the chat
 *  is ending; the chat ended, live or text; it had ended before; or the press failed). */
type ChatNotice = { chat: string; kind: 'pressed' | 'done' | 'doneText' | 'gone' | 'failed' };
const CHAT_OVER = { done: 'reachy.endChatDone', doneText: 'reachy.endChatDoneText', gone: 'reachy.endChatGone' } as const;

const onVisibilityChange = (notify: () => void) => {
  document.addEventListener('visibilitychange', notify);
  return () => document.removeEventListener('visibilitychange', notify);
};
const pageVisible = () => document.visibilityState === 'visible';

/**
 * `key` and its values, or `text` already worded (the server's reply when it refuses the dose).
 * `noDose`: no dose could be used, so point to "Talk to Reachy now" for checking the robot alone.
 */
interface TestNotice { key?: string; text?: string; name?: string; time?: string; from?: string; noDose?: boolean }

const notDueNotice = (name: string, dose: { scheduled_time?: string | null; due_from?: string | null }): TestNotice =>
  ({ key: 'reachy.testAlertNotDue', name, time: clockTime(dose.scheduled_time), from: clockTime(dose.due_from),
     noDose: true });

const TITLE = 'font-title text-title-lg text-on-surface';
const TEXT = 'font-body text-body-md text-on-surface-variant';

/** A grey box with words and the buttons that belong to them. */
const Box = ({ children }: { children: ReactNode }) => <Panel><div className="flex flex-col gap-gutter-sm">{children}</div></Panel>;

/** A notice to agree to, word for word, with both answers in sight under it while it is read. */
function NoticeToAccept({ document, accept, onAccept, onCancel, busy }: {
  document: LegalResponse['document']; accept: string; onAccept: () => void; onCancel: () => void; busy: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div className="flex flex-col gap-gutter-sm">
      <Card as="div" soft><LegalDocument document={document} /></Card>
      <FormEnd page show={false}>
        <div className="flex flex-col gap-gutter-sm sm:flex-row">
          <Button look="filled" onClick={onAccept} disabled={busy} className="sm:flex-1">{accept}</Button>
          <Button onClick={onCancel}>{t('common.cancel')}</Button>
        </div>
      </FormEnd>
    </div>
  );
}

export default function ReachyCard({ children }: { children?: ReactNode }) {
  const { t, i18n } = useTranslation();
  const { ask, confirmWindow } = useConfirm();
  const [status, setStatus] = useState<ReachyStatus | null>(null);
  const [consented, setConsented] = useState(false);
  const [listening, setListening] = useState(false);
  const [checkins, setCheckins] = useState(false);
  const [memory, setMemory] = useState(false);
  const [memoryOffNotice, setMemoryOffNotice] = useState(false);
  const [memoryNoticeTop, setMemoryNoticeTop] = useState(false);
  const [notice, setNotice] = useState<LegalResponse | null>(null);
  const [memoryNotice, setMemoryNotice] = useState<LegalResponse | null>(null);
  const [token, setToken] = useState('');
  useMenuAway(token !== '');   // the key is shown only once: a wrong tap would lose it
  const [kebbiNotice, setKebbiNotice] = useState<KebbiNotice | null>(null);
  /** The robot (device_id) Kebbi was last told to be, kept on Kebbi. Only Kebbi has its key, so it is online once
   *  Kebbi uses it, and while it is there is nothing to connect. */
  const [kebbiDevice, setKebbiDevice] = useState(() => localStorage.getItem(KEBBI_DEVICE));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [testNotice, setTestNotice] = useState<TestNotice | null>(null);
  const [lineReminderNotice, setLineReminderNotice] = useState('');
  const [robotReminderNotice, setRobotReminderNotice] = useState('');
  const [demoSent, setDemoSent] = useState(false);
  const [demoEnded, setDemoEnded] = useState<'' | 'stopped' | 'cleared' | 'none'>('');
  /** The call name being typed; null shows the saved one. */
  const [nameDraft, setNameDraft] = useState<string | null>(null);
  const [nameNotice, setNameNotice] = useState<'saved' | 'invalid' | null>(null);
  /** Status reads left after a microphone change (quick fix 8). */
  const [micRereads, setMicRereads] = useState(0);
  /** The microphone button's request is on its way (quick fix 9), and what its answer said. */
  const [micPending, setMicPending] = useState(false);
  const [micNotice, setMicNotice] = useState<'applied' | 'saved' | null>(null);
  /** The chat an End conversation press ended (never offered again, also while a status still lists it as it ends),
   *  and what the last press's answer said (ChatNotice). */
  const [endedChat, setEndedChat] = useState<string | null>(null);
  const [chatNotice, setChatNotice] = useState<ChatNotice | null>(null);
  /** Failed status re-reads: each one starts the wait for the next read again. */
  const [rereadsFailed, setRereadsFailed] = useState(0);
  /** Counts the statuses the card got from anything but a microphone re-read: a re-read sent before one of them came
   *  is older and is dropped, so it never puts another switch back (review of quick fix 8). */
  const statusAnswers = useRef(0);
  const showStatus = useCallback((next: ReachyStatus) => {
    statusAnswers.current += 1;
    setStatus(next);
  }, []);

  const load = useCallback(async () => {
    const [robot, consent] = await Promise.all([fetchReachyStatus(), fetchConsentStatus()]);
    const current = (name: string) => {
      const scope = consent.scopes[name];
      return !!scope?.granted && scope.terms_version === consent.terms_version;
    };
    return { robot, consented: current('robot_camera'), listening: current('robot_microphone'),
             checkins: CHECKIN_SCOPES.every(current), memory: current('conversation_memory') };
  }, []);

  const refresh = useCallback(async () => {
    const next = await load();
    setConsented(next.consented);
    setListening(next.listening);
    setCheckins(next.checkins);
    setMemory(next.memory);
    if (next.memory) setMemoryOffNotice(false);
    showStatus(next.robot);
    return next;
  }, [load, showStatus]);

  useEffect(() => {
    let active = true;
    load().then(
      next => { if (active) { setConsented(next.consented); setListening(next.listening); setCheckins(next.checkins); setMemory(next.memory); setStatus(next.robot); } },
      () => { if (active) setError('reachy.loadFailed'); },
    );
    return () => { active = false; };
  }, [load]);

  // The robot's microphone (quick fix 8). The robot reports the daemon's volume at each heartbeat (null: an older
  // robot, or its daemon did not answer); only an online robot's report is current. While the switch and that volume
  // disagree, the robot has not applied the switch yet. Off with a volume above 0: the robot sets 0 at every
  // heartbeat. On at 0: the robot raises only a volume it muted itself, so once the re-reads after a change are over
  // the card says where to raise it instead of waiting for ever (review of quick fix 8).
  const micVolume = status?.online ? status.mic_volume ?? null : null;
  const micDisagrees = micVolume !== null && (status?.mic_muted ? micVolume > 0 : micVolume === 0);
  const micApplying = micDisagrees && (!!status?.mic_muted || micRereads > 0);
  const micAtZero = micDisagrees && !micApplying;
  // The state line: the server's switch, and while the robot is online the volume it reported (quick fix 9).
  const micState = status?.mic_muted ? t('reachy.micNowOff')
    : micVolume !== null ? t('reachy.micNowOnVolume', { n: micVolume }) : t('reachy.micNowOn');

  useEffect(() => {
    if (!micDisagrees || micRereads <= 0) return;
    let active = true;
    const timer = window.setTimeout(() => {
      const sent = statusAnswers.current;   // a status the card gets meanwhile is newer than this read's answer
      fetchReachyStatus()
        .then(next => { if (active && statusAnswers.current === sent) setStatus(next); },
              () => undefined)   // a failed read waits for the next one
        .finally(() => { if (active) setMicRereads(left => left - 1); });
    }, MIC_REREAD_MS);
    return () => { active = false; window.clearTimeout(timer); };
  }, [micDisagrees, micRereads]);

  useEffect(() => {
    if (micNotice !== 'applied') return;
    const timer = window.setTimeout(() => setMicNotice(null), MIC_APPLIED_MS);
    return () => window.clearTimeout(timer);
  }, [micNotice]);

  // While the card is open on a visible page and a robot is paired, the status is read again STATUS_REREAD_MS after the
  // last one the card got (any status starts the wait again; so does a failed read). A read sent before another answer
  // came is dropped, as the microphone re-reads are, so an older answer never overwrites a newer one.
  const visible = useSyncExternalStore(onVisibilityChange, pageVisible);
  useEffect(() => {
    if (!status?.paired || !visible) return;
    let active = true;
    const timer = window.setTimeout(() => {
      const sent = statusAnswers.current;
      Promise.race([fetchReachyStatus().catch(() => null), pause(STATUS_REREAD_MS)]).then(next => {   // null: it failed or hangs
        if (!active) return;
        if (!next) setRereadsFailed(count => count + 1);
        else if (statusAnswers.current === sent) showStatus(next);
      });
    }, STATUS_REREAD_MS);
    return () => { active = false; window.clearTimeout(timer); };
  }, [status, visible, rereadsFailed, showStatus]);
  const runningChat = status?.chat_id ?? null;
  // A notice about one chat goes once another chat runs: "Conversation ended" over a new chat's button would
  // contradict it, and a failed press was about the chat before.
  if (chatNotice && runningChat !== null && runningChat !== chatNotice.chat) setChatNotice(null);
  /** The chat whose End conversation button shows: the one the server says runs, unless a press already ended it. */
  const shownChat = runningChat !== null && runningChat !== endedChat ? runningChat : null;
  /** The last press on that chat: on its way, or failed (said right under the button, which stays to be pressed again). */
  const shownPress = chatNotice && chatNotice.chat === shownChat ? chatNotice.kind : null;
  // A press's answer appears where the press was, but a phone's fixed bottom bar can cover it (a button just above
  // the bar puts the words under it): it is scrolled into view, its scroll margins clearing the bar and the header.
  const chatNoticeRef = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    chatNoticeRef.current?.scrollIntoView({ block: 'nearest' });
  }, [chatNotice]);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError('');
    setNameNotice(null);
    setMicNotice(null);
    try {
      await action();
    } catch (cause) {
      setError(cause instanceof Error && cause.message === 'robot_consent_required' ? 'reachy.consentRequired' : 'reachy.actionFailed');
    } finally {
      setBusy(false);
    }
  };

  const openNotice = () => run(async () => setNotice(await fetchLegal('robot', i18n.language)));

  const acceptNotice = () => run(async () => {
    if (!notice || notice.language !== legalLanguage(i18n.language)) {
      setNotice(await fetchLegal('robot', i18n.language));
      return;
    }
    await postConsent({
      kind: 'robot', terms_version: notice.terms_version, language: notice.language,
      document_sha256: notice.sha256, scopes: { robot_camera: true }, source: 'pairing',
    });
    setNotice(null);
    const next = await refresh();
    setMemoryOffNotice(!next.memory);
  });

  const pair = () => run(async () => {
    const result = await pairReachy();
    setToken(result.token);
    await refresh();
  });

  // Only on Kebbi's own screen: the key goes straight to the program that runs Kebbi, so nobody copies it.
  const connectKebbi = () => run(async () => {
    setKebbiNotice(null);
    const kebbi = window.Kebbi;
    if (!kebbi || !await ask(t('reachy.connectKebbiConfirm'), { yes: t('reachy.connectKebbiYes') })) return;
    const state = kebbi.state();   // before pairing, which disconnects the account's other robot
    if (state !== 'ready') {
      setKebbiNotice(state === 'medicine' ? 'Medicine' : 'NoLaptop');
      return;
    }
    const { device_id, token: key } = await pairReachy();
    setKebbiNotice('Wait');
    setKebbiDevice(device_id);
    localStorage.setItem(KEBBI_DEVICE, device_id);
    showStatus({ ...status, paired: true, device_id, online: false });   // so the card goes on reading the status
    let online = false;
    if (kebbi.connect(key)) {
      for (const end = Date.now() + KEBBI_WAIT_MS; !online && Date.now() < end;) {
        await pause(KEBBI_REREAD_MS);
        // A read that fails or hangs waits for the next one
        const next = await Promise.race([fetchReachyStatus().catch(() => null), pause(KEBBI_REREAD_MS * 2)]);
        if (next) showStatus(next);
        online = next?.device_id === device_id && !!next.online;
      }
    }
    setKebbiNotice(online ? 'Done' : 'Failed');
  });
  // The card goes on reading the status, so a Kebbi that came later than the wait corrects the notice by itself.
  const kebbiShown = kebbiDevice !== null && status?.device_id === kebbiDevice && status.online ? 'Done'
    : kebbiNotice === 'Done' ? null : kebbiNotice;

  const unpair = () => run(async () => {
    if (!await ask(t('reachy.unpairConfirm'), { yes: t('reachy.unpair'), no: t('reachy.keepPaired') })) return;
    setToken('');
    showStatus(await unpairReachy());
  });

  const postMemory = async (value: boolean) => {
    const legal = await fetchLegal('memory', i18n.language);
    await postConsent({
      kind: 'memory', terms_version: legal.terms_version, language: legal.language,
      document_sha256: legal.sha256, scopes: { conversation_memory: value }, source: 'settings',
    });
  };

  // Withdrawing memory always offers to delete the notes too (memory notice §5).
  const withdrawMemory = async () => {
    await postMemory(false);
    if (await ask(t('memory.deleteAllConfirm'), { yes: t('common.delete'), no: t('memory.keepNotes'), danger: true })) await deleteAllMemory();
  };

  const toggleMemory = (value: boolean) => run(async () => {
    if (value) {
      setMemoryNotice(await fetchLegal('memory', i18n.language));
      return;
    }
    await withdrawMemory();
    await refresh();
  });

  const acceptMemory = () => run(async () => {
    await postMemory(true);
    setMemoryNotice(null);
    await refresh();
  });

  const withdraw = () => run(async () => {
    if (!await ask(t(memory ? 'reachy.withdrawConfirmMemory' : 'reachy.withdrawConfirm'), { yes: t('settings.turnOff'), no: t('settings.keepOn') })) return;
    const legal = await fetchLegal('robot', i18n.language);
    if (status?.paired) await unpairReachy();
    await postConsent({
      kind: 'robot', terms_version: legal.terms_version, language: legal.language,
      document_sha256: legal.sha256, scopes: { robot_camera: false }, source: 'settings',
    });
    if (memory) await withdrawMemory();
    setToken('');
    await refresh();
  });

  const toggleAutoRecord = (value: boolean) => run(async () => showStatus(await updateReachySettings({ auto_record: value })));

  const toggleMealRetry = (value: boolean) => run(async () => showStatus(await updateReachySettings({ meal_retry: value })));

  const toggleAttention = (value: boolean) => run(async () => showStatus(await updateReachySettings({ attention: value })));

  const toggleWake = (value: boolean) => run(async () => showStatus(await updateReachySettings({ wake: value })));

  // Off has the robot app set the daemon's microphone volume to 0. Quick fix 9: the server applies a press on the robot
  // at once when it reaches the robot app (mic_applied: the answer is the new state). Otherwise the robot applies it at
  // its next heartbeat, and the card reads the status again until the robot reports the new volume.
  const pressMic = (muted: boolean) => run(async () => {
    setMicPending(true);
    try {
      const next = await updateReachySettings({ mic_muted: muted });
      showStatus(next);
      setMicRereads(next.mic_applied ? 0 : MIC_REREADS);
      setMicNotice(next.mic_applied ? 'applied' : 'saved');
    } finally {
      setMicPending(false);
    }
  });

  // "" goes back to the registered name. A name the server refuses (422 invalid_call_name) is explained next to the
  // field, and the typed name stays so it can be fixed.
  const saveCallName = (value: string) => run(async () => {
    try {
      showStatus(await updateReachySettings({ call_name: value }));
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 422) {
        setNameNotice('invalid');
        return;
      }
      throw cause;
    }
    setNameDraft(null);
    setNameNotice('saved');
  });

  const toggleCheckins = (value: boolean) => run(async () => {
    if (!value && memory && !await ask(t('reachy.checkinsOffConfirmMemory'), { yes: t('settings.turnOff'), no: t('settings.keepOn') })) return;
    const legal = await fetchLegal('robot', i18n.language);
    // On: everything a check-in needs (the notice: check-ins only with safety alerts). Off: the conversation
    // scopes only; the microphone stays as the "I finished" switch has it.
    const scopes = value
      ? Object.fromEntries(CHECKIN_SCOPES.map(scope => [scope, true]))
      : { cloud_voice: false, conversation_analysis: false, safety_alerts: false };
    await postConsent({
      kind: 'robot', terms_version: legal.terms_version, language: legal.language,
      document_sha256: legal.sha256, scopes, source: 'settings',
    });
    if (!value && memory) await withdrawMemory();
    await refresh();
  });

  const talkNow = () => run(async () => {
    setTestNotice(null);
    await startCheckin();
    setTestNotice({ key: 'conversations.checkinQueued' });
    await refresh();
  });

  // "End conversation", for when 小慈 missed the goodbye: the running chat ends at the first press, whatever goes on in
  // it. The button says so from the press on and goes once the server answered OK. A chat that had ended meanwhile
  // (no_chat_running, the one refusal) reloads the card; a failure is said right under the button and keeps it, never
  // only in the card's alert at its bottom.
  const endChat = (id: string) => run(async () => {
    setChatNotice({ chat: id, kind: 'pressed' });
    try {
      const result = await endCheckin(id);
      setChatNotice({ chat: id, kind: result.live ? 'done' : 'doneText' });
    } catch (cause) {
      const gone = cause instanceof ApiError && cause.message === 'no_chat_running';
      setChatNotice({ chat: id, kind: gone ? 'gone' : 'failed' });
      if (!gone) return;
    }
    setEndedChat(id);
    await refresh().catch(() => undefined);   // the chat has ended either way; the re-reads catch up
  });

  const sendLineReminderNow = () => run(async () => {
    setLineReminderNotice('');
    try {
      const result = await notifyApi.sendManualMedicationReminder();
      setLineReminderNotice(t('reachy.manualReminderSent', { count: result.sent }));
    } catch (cause) {
      const detail = cause instanceof Error ? cause.message : '';
      setLineReminderNotice(detail === 'no_linked_line'
        ? t('reachy.manualReminderNoLine') : t('reachy.manualReminderFailed'));
    }
  });

  const sendRobotReminderNow = () => run(async () => {
    setRobotReminderNotice('');
    await startCheckin();
    setRobotReminderNotice(t('reachy.robotReminderQueued'));
    await refresh();
  });

  // A dose of the demo medicine, Acetal 500mg, made now; Reachy comes for it at once and family get the LINE
  // confirmation as for a real dose (quick fix 6). Not paired and a busy slot are said in this card's words; run()
  // words the rest. Not paired also reloads the card, so it shows its Pair button again (review of quick fix 6).
  const sendDemoDose = () => run(async () => {
    setDemoSent(false);
    setDemoEnded('');
    try {
      await startDemoDose();
    } catch (cause) {
      if (cause instanceof ApiError && cause.message === 'robot_not_paired') {
        setError('reachy.demoDoseNotPaired');
        await refresh().catch(() => undefined);   // a failed reload keeps the words above
        return;
      }
      if (cause instanceof ApiError && cause.message === 'slot_busy') {
        setError('reachy.demoDoseSlotBusy');
        return;
      }
      throw cause;
    }
    setDemoSent(true);
    await refresh();
  });

  // End the demo dose's visit (8 Dec 2026, as on the demo booth): Reachy stops and rests when it was in that visit.
  const stopDemoDose = () => run(async () => {
    setDemoSent(false);
    const ended = await endDemoDose();
    setDemoEnded(ended.robot_stopped ? 'stopped' : ended.cleared ? 'cleared' : 'none');
    await refresh();
  });

  const toggleListening = (value: boolean) => run(async () => {
    const legal = await fetchLegal('robot', i18n.language);
    await postConsent({
      kind: 'robot', terms_version: legal.terms_version, language: legal.language,
      document_sha256: legal.sha256, scopes: { robot_microphone: value }, source: 'settings',
    });
    await refresh();
  });

  // The test uses a real dose, so only one that is due now (nearest to its time first), never a later one, nor (with
  // overdose protection on) one missed past halfway to the next, and the notice says which dose it is and that
  // confirming it records it as taken. Even with protection off it never takes a later dose (3 Oct 2026).
  const sendTestAlert = () => run(async () => {
    setTestNotice(null);
    const [doses, protection] = await Promise.all([fetchTodayDoses(), fetchOverdoseProtection()]);
    const now = Date.now();
    const dose = dueDose(doses, now, protection);
    if (!dose) {
      const next = nextDose(doses, now);
      setTestNotice(next ? notDueNotice(next.name, next)
        : doses.length > 0 ? { key: 'reachy.testAlertAllDone', noDose: true } : { key: 'reachy.testAlertNoDose' });
      return;
    }
    try {
      await queueReachyTask(dose.id);
    } catch (cause) {
      const refusal = cause instanceof ApiError ? doseRefusal(cause.body) : null;
      if (!refusal) throw cause;
      rememberRefusal(refusal, dose.med_id);
      // Too soon, daily maximum or missed: the server's own sentence (in this card's words when the patient's
      // language differs from the page's). Not due yet: its times, in this card's words, unless the server worded it.
      const later = hasReplyFor(refusal, i18n.language) ? null : notDueYet(refusal);
      setTestNotice(later ? notDueNotice(dose.name, later)
        : { text: refusalMessage(refusal, t, i18n.language), noDose: true });
      return;
    }
    setTestNotice({ key: 'reachy.testAlertSent', name: dose.name, time: clockTime(dose.scheduled_time) });
    await refresh();
  });

  // Only an online robot's report is current. `idle`: no session is attached, so the camera isn't read.
  const camera = status?.online ? status.camera ?? null : null;
  const cameraProblem = !!camera && CAMERA_PROBLEMS.includes(camera.state);
  // The fps is a 10 s average that still counts the frames from before a stall, so a camera not working shows none.
  const cameraRate = !camera || camera.state === 'idle' ? null
    : cameraProblem ? '—' : camera.fps != null ? `${camera.fps.toFixed(1)} fps` : null;

  // The memory notice opens next to what asked for it: the reminder after pairing again (shown before the memory
  // switch exists, which needs a paired robot), or the switch.
  const memoryNoticeView = memoryNotice && (
    <NoticeToAccept document={memoryNotice.document} accept={t('memory.acceptNotice')} busy={busy}
      onAccept={acceptMemory} onCancel={() => setMemoryNotice(null)} />
  );
  const kebbiGood = kebbiShown === 'Wait' || kebbiShown === 'Done';
  /** "Talk to Reachy now" is said under its own button, the rest under the test button. */
  const talkQueued = testNotice?.key === 'conversations.checkinQueued';

  return (
    <>
    <section className="flex flex-col gap-gutter-md" aria-labelledby="reachy-title">
      <Card as="div" raised>
        <div className="flex flex-wrap items-center gap-gutter-md">
          <Xiaoci />
          <div className="min-w-0 flex-[1_1_9rem]">
            <h2 id="reachy-title" className={TITLE}>{t('reachy.title')}</h2>
            <p className={TEXT}>{t('reachy.subtitle')}</p>
          </div>
          {status?.paired && (status.online ? <Badge tone="fine" dot>{t('reachy.online')}</Badge>
            : <Badge tone="look" icon="cloud_off">{t('reachy.offline')}</Badge>)}
        </div>

        {status === null && !error && (
          <p role="status" className={`flex items-center gap-gutter-sm ${TEXT}`}>
            <Icon name="progress_activity" className="animate-spin text-headline-md text-primary" />{t('common.loading')}
          </p>
        )}

        {status === null && error && (
          <Notice role="alert" icon="cloud_off" tone="error"
            action={<Button look="link" icon="refresh" onClick={() => { setError(''); refresh().catch(() => setError('reachy.loadFailed')); }}>{t('home.tryAgain')}</Button>}>
            {t(error)}
          </Notice>
        )}

        {status && !consented && !notice && (
          <Button look="filled" icon="description" onClick={openNotice} disabled={busy}>{t('reachy.reviewNotice')}</Button>
        )}

        {status && consented && window.Kebbi && (
          <>
            {kebbiShown !== 'Done' && (
              <Button look="filled" icon="link" onClick={connectKebbi} disabled={busy} busy={kebbiShown === 'Wait'}>{t('reachy.connectKebbi')}</Button>
            )}
            {kebbiShown && (
              <Notice role={kebbiGood ? 'status' : 'alert'} icon={kebbiShown === 'Done' ? 'check_circle' : kebbiGood ? 'info' : 'error'}
                tone={kebbiShown === 'Done' ? 'fine' : kebbiGood ? 'info' : 'look'}>
                {t(`reachy.connectKebbi${kebbiShown}`)}
              </Notice>
            )}
          </>
        )}

        {status && consented && !status.paired && !window.Kebbi && (
          <Button look="filled" icon="link" onClick={pair} disabled={busy}>{t('reachy.pair')}</Button>
        )}

        {memoryOffNotice && !memory && (
          <Box>
            <p role="status" className="font-body text-body-lg text-on-surface">{t('reachy.memoryOffNotice')}</p>
            <Button look="strong" onClick={() => { setMemoryNoticeTop(true); void toggleMemory(true); }} disabled={busy}>{t('reachy.turnOnMemory')}</Button>
            <Button onClick={() => setMemoryOffNotice(false)}>{t('common.cancel')}</Button>
          </Box>
        )}

        {token && (
          <Box>
            <p className="font-title text-title-md text-on-surface">{t('reachy.tokenOnce')}</p>
            <code className="break-all rounded-md border border-outline-variant bg-surface-container-lowest p-gutter-sm text-body-md">{token}</code>
            <Button icon="content_copy" onClick={() => void navigator.clipboard?.writeText(token)}>{t('reachy.copyToken')}</Button>
            <p className={TEXT}>{t('reachy.tokenHelp')}</p>
          </Box>
        )}

        {status?.paired && (
          <>
            {cameraProblem && <Notice role="alert" icon="videocam_off" tone="look">{t('reachy.cameraNotWorking')}</Notice>}
            {shownChat && (
              <Box>
                <p className="flex items-center gap-gutter-sm font-title text-title-md text-on-surface"><Icon name="forum" className="text-title-lg text-primary" />{t('reachy.endChatRunning')}</p>
                <Button look="filled" icon="close" onClick={() => void endChat(shownChat)} disabled={busy} busy={shownPress === 'pressed'}
                  aria-describedby="reachy-end-chat-help">
                  {t(shownPress === 'pressed' ? 'reachy.endChatPressed' : 'reachy.endChat')}
                </Button>
                {shownPress === 'failed' && (
                  <p role="alert" ref={chatNoticeRef} className="flex scroll-mb-28 items-start gap-gutter-xs font-body text-body-md text-error">
                    <Icon name="error" className="mt-[0.1875rem] text-title-md" />{t('reachy.endChatFailed')}
                  </p>
                )}
                <p id="reachy-end-chat-help" className={TEXT}>{t('reachy.endChatHelp')}</p>
              </Box>
            )}
            {chatNotice && chatNotice.kind !== 'pressed' && chatNotice.kind !== 'failed' && (
              <p role="status" ref={chatNoticeRef} className="flex scroll-mb-28 items-center gap-gutter-sm rounded-lg bg-surface-variant p-gutter-md font-title text-title-md text-primary">
                <Icon name="check_circle" className="text-headline-md" />{t(CHAT_OVER[chatNotice.kind])}
              </p>
            )}
            {checkins && <Button look="strong" icon="mic" onClick={talkNow} disabled={busy}>{t('conversations.talkNow')}</Button>}
            {talkQueued && <Notice role="status" icon="check_circle" tone="fine">{t('conversations.checkinQueued')}</Notice>}
          </>
        )}
      </Card>

      {notice && (
        <NoticeToAccept document={notice.document} accept={t('reachy.acceptCamera')} busy={busy} onAccept={acceptNotice} onCancel={() => setNotice(null)} />
      )}
      {memoryNoticeTop && memoryNoticeView}

      {status?.paired && (
        <>
          {/* Quick fix 9: one button instead of a switch, applied on the robot at once when the server reaches it. */}
          <Card as="div">
            <div className="flex items-start gap-gutter-sm">
              <Icon name={status.mic_muted ? 'mic_off' : 'mic'} className={`mt-[0.1875rem] text-headline-md ${status.mic_muted ? 'text-secondary' : 'text-primary'}`} />
              <div className="flex min-w-0 flex-col gap-gutter-xs">
                <h2 className={TITLE}>{t('reachy.micSwitch')}</h2>
                <span id="reachy-mic-state" className="font-label text-label-md text-on-surface">{micState}</span>
                <span id="reachy-mic-help" className={TEXT}>{t('reachy.micSwitchHelp')}</span>
              </div>
            </div>
            <Button look={status.mic_muted ? 'strong' : 'outlined'} onClick={() => void pressMic(!status.mic_muted)} disabled={busy} busy={micPending}
              aria-describedby="reachy-mic-state reachy-mic-help" className="sm:self-start">
              {t(micPending ? 'reachy.micApplying' : status.mic_muted ? 'reachy.micTurnOn' : 'reachy.micTurnOff')}
            </Button>
            {micNotice === 'applied' && <p role="status" className="font-label text-label-md text-primary">{t('reachy.micApplied')}</p>}
            {micNotice === 'saved' && <p role="status" className="font-label text-label-md text-primary">{t('reachy.micSaved')}</p>}
            {micApplying && !micPending && <p role="status" className="font-label text-label-md text-secondary">{t('reachy.micApplying')}</p>}
            {micAtZero && !micPending && <p role="status" className="font-label text-label-md text-secondary">{t('reachy.micAtZero')}</p>}
          </Card>

          <Card as="div">
            <h2 className={TITLE}>{t('reachy.groupMedicine')}</h2>
            <Switches>
              <SwitchRow title={t('reachy.autoRecord')} help={t('reachy.autoRecordHelp')} checked={!!status.auto_record} disabled={busy}
                onChange={value => void toggleAutoRecord(value)} />
              <SwitchRow title={t('reachy.mealRetry')} help={t('reachy.mealRetryHelp')} checked={!!status.meal_retry} disabled={busy}
                onChange={value => void toggleMealRetry(value)} />
              <SwitchRow title={t('reachy.listen')} help={t('reachy.listenHelp')} checked={listening} disabled={busy}
                onChange={value => void toggleListening(value)} />
            </Switches>
          </Card>

          <Card as="div">
            <h2 className={TITLE}>{t('reachy.groupChat')}</h2>
            <Switches>
              <SwitchRow title={t('reachy.checkins')} help={t('reachy.checkinsHelp')} checked={checkins} disabled={busy}
                onChange={value => void toggleCheckins(value)} />
              {(checkins || memory) && (
                <SwitchRow title={t('memory.switch')} help={t('memory.switchHelp')} checked={memory} disabled={busy}
                  onChange={value => { setMemoryNoticeTop(false); void toggleMemory(value); }} />
              )}
            </Switches>
            {checkins && status.alert_contacts === 0 && (
              <Notice role="alert" icon="warning" tone="look" action={<Button look="link" to="/family" end="chevron_right">{t('menu.family')}</Button>}>
                {t('reachy.noAlertContacts')}
              </Notice>
            )}
            <form className="flex flex-col gap-gutter-sm border-t border-outline-variant/40 pt-gutter-md"
              onSubmit={event => { event.preventDefault(); if (nameDraft !== null) void saveCallName(nameDraft.trim()); }}>
              <TextField label={t('reachy.callName')} help={t('reachy.callNameHelp')} maxLength={40} autoComplete="off"
                placeholder={t('reachy.callNamePlaceholder')} value={nameDraft ?? status.call_name ?? ''} disabled={busy}
                error={nameNotice === 'invalid' && t('reachy.callNameInvalid')}
                onChange={event => { setNameDraft(event.target.value); setNameNotice(null); }} />
              <div className="flex flex-wrap items-center gap-gutter-sm">
                <Button type="submit" disabled={busy || nameDraft === null}>{t('common.save')}</Button>
                {status.call_name_custom && (
                  <Button look="link" onClick={() => void saveCallName('')} disabled={busy}>{t('reachy.callNameReset')}</Button>
                )}
                {nameNotice === 'saved' && <p role="status" className="font-label text-label-md text-primary">{t('reachy.callNameSaved')}</p>}
              </div>
            </form>
          </Card>
          {!memoryNoticeTop && memoryNoticeView}
        </>
      )}

      {/* What family or staff set up: rarely needed, each behind its name */}
      <div className="flex flex-col gap-gutter-sm pt-gutter-sm">
        <SectionTitle>{t('settings.forHelpers')}</SectionTitle>
        {status?.paired && (
          <FoldCard icon="forum" title={t('reachy.groupAnswer')}>
            <div className="px-gutter-sm"><Switches>
              <SwitchRow title={t('reachy.attention')} help={t('reachy.attentionHelp')} checked={status.attention !== false} disabled={busy}
                onChange={value => void toggleAttention(value)} />
              {/* The wake call (test only, like live voice): 小慈 listens for its name while it rests. */}
              {status.live_voice_test && (
                <SwitchRow title={t('reachy.wake')} help={t('reachy.wakeHelp')} checked={status.wake !== false} disabled={busy}
                  onChange={value => void toggleWake(value)} />
              )}
              {status.live_voice_test && (
                // Live voice is the default for every check-in while the server's test mode is on: no switch here.
                <div className="py-gutter-md">
                  <p className="font-title text-title-md text-on-surface">{t('reachy.liveVoice')}</p>
                  <p className={`mt-gutter-xs ${TEXT}`}>{t('reachy.liveVoiceHelp')}</p>
                </div>
              )}
            </Switches></div>
          </FoldCard>
        )}
        {children && <FoldCard icon="timer" title={t('settings.timingsTitle')}>{children}</FoldCard>}
        {status && (status.paired || status.demo_mode) && (
          <FoldCard icon="play_circle" title={t('reachy.groupTest')}>
            <div className="flex flex-col gap-gutter-sm">
              {status.paired && (
                <>
                  <Button icon="notifications_active" onClick={sendTestAlert} disabled={busy}>{t('reachy.testAlert')}</Button>
                  {testNotice && !talkQueued && (
                    <Notice role="status" icon="info">
                      {testNotice.text ?? t(testNotice.key ?? '', { name: testNotice.name, time: testNotice.time, from: testNotice.from })}
                      {testNotice.noDose && checkins && ` ${t('reachy.testAlertTalkInstead', { label: t('conversations.talkNow') })}`}
                    </Notice>
                  )}
                  <Button icon="smart_toy" onClick={sendRobotReminderNow} disabled={busy}>{t('reachy.robotReminderNow')}</Button>
                  {robotReminderNotice && <Notice role="status" icon="info">{robotReminderNotice}</Notice>}
                  <Button icon="send" onClick={sendLineReminderNow} disabled={busy}>{t('reachy.manualReminderNow')}</Button>
                  {lineReminderNotice && <Notice role="status" icon="info">{lineReminderNotice}</Notice>}
                  <div className="mt-gutter-sm flex flex-col gap-gutter-sm border-t border-outline-variant/40 pt-gutter-md">
                    <p id="reachy-demo-dose-help" className={TEXT}>{t('reachy.demoDoseHelp')}</p>
                    {/* Offline, a press queues a task that waits, and the minute job may send family a robot-offline notice. */}
                    {!status.online && <Notice icon="cloud_off" tone="look">{t('reachy.demoDoseOffline')}</Notice>}
                    <Button icon="medication" onClick={sendDemoDose} disabled={busy} aria-describedby="reachy-demo-dose-help">{t('reachy.demoDose')}</Button>
                    <Button onClick={stopDemoDose} disabled={busy}>{t('reachy.demoDoseEnd')}</Button>
                    {demoSent && <Notice role="status" icon="check_circle" tone="fine">{t('reachy.demoDoseSent')}</Notice>}
                    {demoEnded && (
                      <Notice role="status" icon="info">
                        {t(demoEnded === 'stopped' ? 'reachy.demoDoseEnded' : demoEnded === 'cleared' ? 'reachy.demoDoseCleared' : 'reachy.demoDoseNone')}
                      </Notice>
                    )}
                  </div>
                </>
              )}
              {status.demo_mode && <DoseResetButton disabled={busy} />}
            </div>
          </FoldCard>
        )}
        {status?.paired && (
          <FoldCard icon="speed" title={t('reachy.groupConnection')}>
            <dl className="grid grid-cols-1 gap-x-gutter-md gap-y-gutter-xs px-gutter-sm font-body text-body-md text-on-surface-variant min-[360px]:grid-cols-[auto_1fr] [&_dd]:text-on-surface">
              <dt>{t('reachy.lastSeen')}</dt>
              <dd>{formatSince(status.last_seen_at ?? null, i18n.language) || '—'}</dd>
              <dt>{t('reachy.cameraRate')}</dt>
              <dd>{status.landmark_fps != null ? `${status.landmark_fps.toFixed(1)} fps` : '—'}</dd>
              {cameraRate != null && (
                <>
                  <dt>{t('reachy.robotCamera')}</dt>
                  <dd>{cameraRate}</dd>
                </>
              )}
              <dt>{t('reachy.lastTask')}</dt>
              <dd className="[overflow-wrap:anywhere]">{status.last_task ? `${clockTime(status.last_task.slot_time)} · ${status.last_task.status}` : '—'}</dd>
            </dl>
            <Button look="leave" onClick={unpair} disabled={busy} className="mt-gutter-md w-full">{t('reachy.unpair')}</Button>
          </FoldCard>
        )}
      </div>

      {/* In sight at the bottom of the screen, wherever on this long page the press was */}
      {status && error && <Notice role="alert" icon="error" tone="error" className="sticky bottom-[calc(var(--tabbar,0px)+16px)] z-10 shadow-lg">{t(error)}</Notice>}
    </section>

    {status && consented && (
      <Button look="leave" icon="videocam_off" onClick={withdraw} disabled={busy}>{t('reachy.withdraw')}</Button>
    )}
    {confirmWindow}
    </>
  );
}
