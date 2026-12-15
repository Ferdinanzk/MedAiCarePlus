import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { useTranslation } from 'react-i18next';
import { BellRing, Bot, Copy, Loader2, MessageCircle, MessageCircleOff, Mic, MicOff, Pill } from 'lucide-react';
import LegalDocument from './LegalDocument';
import DoseResetButton from './DoseResetButton';
import { fetchConsentStatus, fetchLegal, legalLanguage, postConsent, type LegalResponse } from '../lib/consent-api';
import { clockTime, doseRefusal, dueDose, hasReplyFor, nextDose, notDueYet, refusalMessage, rememberRefusal } from '../lib/doses';
import { deleteAllMemory } from '../lib/memory-api';
import { fetchOverdoseProtection, notifyApi } from '../lib/notify-api';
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
/** What an End conversation press got: the chat it was about, and the answer (the chat ended, live or text; it had
 *  ended; a refusal: a medicine step or a reminder runs, the patient is speaking, the chat is ending by itself; or any
 *  other failure). */
type ChatNotice = { chat: string; kind: 'done' | 'doneText' | 'gone' | 'medicine' | 'speaking' | 'ending' | 'failed' };
/** The server's 409 details for a press, and the notice each one gives. */
const CHAT_REFUSALS = new Map<string, ChatNotice['kind']>([
  ['medicine_in_progress', 'medicine'], ['patient_speaking', 'speaking'], ['chat_ending', 'ending'],
  ['no_chat_running', 'gone'],
]);
const CHAT_NOTICE_TEXT: Record<ChatNotice['kind'], string> = {
  done: 'reachy.endChatDone', doneText: 'reachy.endChatDoneText', gone: 'reachy.endChatGone',
  medicine: 'reachy.endChatMedicine', speaking: 'reachy.endChatSpeaking', ending: 'reachy.endChatEnding',
  failed: 'reachy.endChatFailed',
};
/** The answers shown right under the button, which stays to be pressed again. */
const UNDER_BUTTON: ChatNotice['kind'][] = ['medicine', 'speaking', 'ending', 'failed'];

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

export default function ReachyCard() {
  const { t, i18n } = useTranslation();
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
  // contradict it, and a refusal was about the chat before.
  if (chatNotice && runningChat !== null && runningChat !== chatNotice.chat) setChatNotice(null);
  /** The chat whose End conversation button shows: the one the server says runs, unless a press already ended it. */
  const shownChat = runningChat !== null && runningChat !== endedChat ? runningChat : null;
  /** A refusal or a failure of the last press, shown right under the button while that chat still shows. */
  const chatRefusal = chatNotice && chatNotice.chat === shownChat && UNDER_BUTTON.includes(chatNotice.kind)
    ? chatNotice : null;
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
    if (!kebbi || !confirm(t('reachy.connectKebbiConfirm'))) return;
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
    if (!confirm(t('reachy.unpairConfirm'))) return;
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
    if (confirm(t('memory.deleteAllConfirm'))) await deleteAllMemory();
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
    if (!confirm(t(memory ? 'reachy.withdrawConfirmMemory' : 'reachy.withdrawConfirm'))) return;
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
    if (!value && memory && !confirm(t('reachy.checkinsOffConfirmMemory'))) return;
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

  // "End conversation", for when 小慈 missed the goodbye: the running chat ends as after one. The button goes only once
  // the server answered OK. A chat that had ended meanwhile reloads the card; a refusal (a medicine step or a reminder
  // runs, the patient is speaking, the chat is already ending) or any other failure says why right under the button
  // and keeps it, never only in the card's alert at its bottom.
  const endChat = (id: string) => run(async () => {
    setChatNotice(null);
    try {
      const result = await endCheckin(id);
      setChatNotice({ chat: id, kind: result.live ? 'done' : 'doneText' });
    } catch (cause) {
      const refusal = cause instanceof ApiError && cause.status === 409 ? CHAT_REFUSALS.get(cause.message) : undefined;
      setChatNotice({ chat: id, kind: refusal ?? 'failed' });
      if (refusal !== 'gone') return;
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
    <div className="space-y-4">
      <div className="max-h-96 overflow-y-auto rounded-xl border border-gray-100 p-4"><LegalDocument document={memoryNotice.document} /></div>
      <div className="flex flex-col sm:flex-row gap-3">
        <button onClick={acceptMemory} disabled={busy} className="min-h-12 px-5 py-3 rounded-xl bg-[#0057B8] text-white font-semibold disabled:opacity-50">{t('memory.acceptNotice')}</button>
        <button onClick={() => setMemoryNotice(null)} className="min-h-12 px-5 py-3 rounded-xl bg-gray-100 text-gray-700 font-medium">{t('common.cancel')}</button>
      </div>
    </div>
  );

  return (
    <section className="bg-white rounded-2xl border border-gray-100 p-5 shadow-sm space-y-4" aria-labelledby="reachy-title">
      <div className="flex items-center gap-3">
        <div className="w-10 h-10 rounded-xl bg-blue-50 flex items-center justify-center"><Bot className="w-5 h-5 text-[#0057B8]" /></div>
        <div>
          <h2 id="reachy-title" className="text-base font-semibold text-gray-900">{t('reachy.title')}</h2>
          <p className="text-xs text-gray-500">{t('reachy.subtitle')}</p>
        </div>
      </div>

      {status === null && !error && <p role="status" className="text-sm text-gray-500 flex items-center gap-2"><Loader2 className="w-4 h-4 animate-spin" />{t('common.loading')}</p>}

      {status && !consented && !notice && (
        <button onClick={openNotice} disabled={busy} className="min-h-12 px-5 py-3 rounded-xl bg-[#0057B8] text-white font-semibold disabled:opacity-50">
          {t('reachy.reviewNotice')}
        </button>
      )}

      {notice && (
        <div className="space-y-4">
          <div className="max-h-96 overflow-y-auto rounded-xl border border-gray-100 p-4"><LegalDocument document={notice.document} /></div>
          <div className="flex flex-col sm:flex-row gap-3">
            <button onClick={acceptNotice} disabled={busy} className="min-h-12 px-5 py-3 rounded-xl bg-[#0057B8] text-white font-semibold disabled:opacity-50">{t('reachy.acceptCamera')}</button>
            <button onClick={() => setNotice(null)} className="min-h-12 px-5 py-3 rounded-xl bg-gray-100 text-gray-700 font-medium">{t('common.cancel')}</button>
          </div>
        </div>
      )}

      {status && consented && window.Kebbi && (
        <div className="space-y-3">
          {kebbiShown !== 'Done' && (
            <button onClick={connectKebbi} disabled={busy} className="min-h-12 px-5 py-3 rounded-xl bg-[#0057B8] text-white font-semibold disabled:opacity-50 flex items-center justify-center gap-2">
              {kebbiShown === 'Wait' && <Loader2 className="w-4 h-4 shrink-0 animate-spin" />}{t('reachy.connectKebbi')}
            </button>
          )}
          {kebbiShown && (
            <p role={kebbiShown === 'Wait' || kebbiShown === 'Done' ? 'status' : 'alert'}
              className={`rounded-xl p-3 text-base ${kebbiShown === 'Wait' || kebbiShown === 'Done' ? 'bg-blue-50 text-blue-800' : 'bg-amber-50 text-amber-900'}`}>
              {t(`reachy.connectKebbi${kebbiShown}`)}
            </p>
          )}
        </div>
      )}

      {status && consented && !status.paired && !window.Kebbi && (
        <button onClick={pair} disabled={busy} className="min-h-12 px-5 py-3 rounded-xl bg-[#0057B8] text-white font-semibold disabled:opacity-50">{t('reachy.pair')}</button>
      )}

      {memoryOffNotice && !memory && (
        <div className="rounded-xl bg-blue-50 p-4 space-y-3 text-blue-900">
          <p role="status" className="text-sm">{t('reachy.memoryOffNotice')}</p>
          <div className="flex flex-col sm:flex-row gap-3">
            <button onClick={() => { setMemoryNoticeTop(true); void toggleMemory(true); }} disabled={busy} className="min-h-12 px-5 py-3 rounded-xl bg-[#0057B8] text-white font-semibold disabled:opacity-50">{t('reachy.turnOnMemory')}</button>
            <button onClick={() => setMemoryOffNotice(false)} className="min-h-12 px-5 py-3 rounded-xl bg-gray-100 text-gray-700 font-medium">{t('common.cancel')}</button>
          </div>
        </div>
      )}

      {memoryNoticeTop && memoryNoticeView}

      {token && (
        <div className="rounded-xl bg-amber-50 border border-amber-200 p-4 space-y-2">
          <p className="text-sm font-medium text-amber-900">{t('reachy.tokenOnce')}</p>
          <div className="flex items-center gap-2">
            <code className="flex-1 min-w-0 break-all text-xs bg-white rounded-lg p-2 border border-amber-200">{token}</code>
            <button onClick={() => void navigator.clipboard?.writeText(token)} aria-label={t('reachy.copyToken')} className="min-h-12 min-w-12 flex items-center justify-center rounded-lg bg-white border border-amber-200">
              <Copy className="w-4 h-4" />
            </button>
          </div>
          <p className="text-xs text-amber-800">{t('reachy.tokenHelp')}</p>
        </div>
      )}

      {status?.paired && (
        <div className="space-y-4">
          <dl className="grid grid-cols-2 gap-2 text-sm">
            <dt className="text-gray-500">{t('reachy.connection')}</dt>
            <dd className={status.online ? 'text-green-700 font-medium' : 'text-red-700 font-medium'}>{status.online ? t('reachy.online') : t('reachy.offline')}</dd>
            <dt className="text-gray-500">{t('reachy.lastSeen')}</dt>
            <dd>{status.last_seen_at ? new Date(status.last_seen_at).toLocaleString() : '—'}</dd>
            <dt className="text-gray-500">{t('reachy.cameraRate')}</dt>
            <dd>{status.landmark_fps != null ? `${status.landmark_fps.toFixed(1)} fps` : '—'}</dd>
            {cameraRate != null && (
              <>
                <dt className="text-gray-500">{t('reachy.robotCamera')}</dt>
                <dd>{cameraRate}</dd>
              </>
            )}
            <dt className="text-gray-500">{t('reachy.lastTask')}</dt>
            <dd>{status.last_task ? `${clockTime(status.last_task.slot_time)} · ${status.last_task.status}` : '—'}</dd>
          </dl>
          {cameraProblem && (
            <p role="alert" className="rounded-xl bg-amber-50 border border-amber-200 p-3 text-sm text-amber-900">
              {t('reachy.cameraNotWorking')}
            </p>
          )}
          {shownChat && (
            <div className="rounded-xl bg-blue-50 border border-blue-200 p-4 space-y-3">
              <p className="text-base font-medium text-blue-900">{t('reachy.endChatRunning')}</p>
              <button type="button" onClick={() => void endChat(shownChat)} disabled={busy}
                aria-describedby="reachy-end-chat-help"
                className="min-h-14 w-full sm:w-auto px-6 py-3 rounded-xl bg-[#0057B8] text-white text-lg font-semibold disabled:opacity-50 flex items-center justify-center gap-2">
                {busy ? <Loader2 className="w-5 h-5 shrink-0 animate-spin" /> : <MessageCircleOff className="w-5 h-5 shrink-0" />}
                {t('reachy.endChat')}
              </button>
              {chatRefusal && (
                <p role="alert" ref={chatNoticeRef}
                  className="scroll-mt-20 scroll-mb-28 rounded-lg bg-amber-50 border border-amber-200 p-3 text-base text-amber-900">
                  {t(CHAT_NOTICE_TEXT[chatRefusal.kind])}
                </p>
              )}
              <p id="reachy-end-chat-help" className="text-sm text-blue-900">{t('reachy.endChatHelp')}</p>
            </div>
          )}
          {chatNotice && ['done', 'doneText', 'gone'].includes(chatNotice.kind) && (
            <p role="status" ref={chatNoticeRef} className="scroll-mt-20 scroll-mb-28 rounded-xl bg-blue-50 p-3 text-sm text-blue-800">
              {t(CHAT_NOTICE_TEXT[chatNotice.kind])}
            </p>
          )}
          <label className="flex items-start gap-3 rounded-xl bg-gray-50 p-4">
            <input type="checkbox" className="mt-1 w-5 h-5" checked={!!status.auto_record} disabled={busy}
              onChange={event => void toggleAutoRecord(event.target.checked)} />
            <span>
              <span className="block text-sm font-medium text-gray-900">{t('reachy.autoRecord')}</span>
              <span className="block text-xs text-gray-500 mt-1">{t('reachy.autoRecordHelp')}</span>
            </span>
          </label>
          <label className="flex items-start gap-3 rounded-xl bg-gray-50 p-4">
            <input type="checkbox" className="mt-1 w-5 h-5" checked={!!status.meal_retry} disabled={busy}
              onChange={event => void toggleMealRetry(event.target.checked)} />
            <span>
              <span className="block text-sm font-medium text-gray-900">{t('reachy.mealRetry')}</span>
              <span className="block text-xs text-gray-500 mt-1">{t('reachy.mealRetryHelp')}</span>
            </span>
          </label>
          <label className="flex items-start gap-3 rounded-xl bg-gray-50 p-4">
            <input type="checkbox" className="mt-1 w-5 h-5" checked={status.attention !== false} disabled={busy}
              onChange={event => void toggleAttention(event.target.checked)} />
            <span>
              <span className="block text-sm font-medium text-gray-900">{t('reachy.attention')}</span>
              <span className="block text-xs text-gray-500 mt-1">{t('reachy.attentionHelp')}</span>
            </span>
          </label>
          {status.live_voice_test && (
            // The wake call (test only, like live voice): 小慈 listens for its name while it rests.
            <label className="flex items-start gap-3 rounded-xl bg-gray-50 p-4">
              <input type="checkbox" className="mt-1 w-5 h-5" checked={status.wake !== false} disabled={busy}
                onChange={event => void toggleWake(event.target.checked)} />
              <span>
                <span className="block text-sm font-medium text-gray-900">{t('reachy.wake')}</span>
                <span className="block text-xs text-gray-500 mt-1">{t('reachy.wakeHelp')}</span>
              </span>
            </label>
          )}
          <label className="flex items-start gap-3 rounded-xl bg-gray-50 p-4">
            <input type="checkbox" className="mt-1 w-5 h-5" checked={listening} disabled={busy}
              onChange={event => void toggleListening(event.target.checked)} />
            <span>
              <span className="block text-sm font-medium text-gray-900">{t('reachy.listen')}</span>
              <span className="block text-xs text-gray-500 mt-1">{t('reachy.listenHelp')}</span>
            </span>
          </label>
          {/* Quick fix 9: one button instead of a switch, applied on the robot at once when the server reaches it. */}
          <div className="rounded-xl bg-gray-50 p-4 space-y-3">
            <div className="flex items-start gap-3">
              {status.mic_muted
                ? <MicOff aria-hidden="true" className="mt-0.5 w-5 h-5 shrink-0 text-red-700" />
                : <Mic aria-hidden="true" className="mt-0.5 w-5 h-5 shrink-0 text-[#0057B8]" />}
              <div className="min-w-0">
                <span className="block text-sm font-medium text-gray-900">{t('reachy.micSwitch')}</span>
                <span id="reachy-mic-state" className="block text-sm text-gray-700 mt-1">{micState}</span>
                <span id="reachy-mic-help" className="block text-xs text-gray-500 mt-1">{t('reachy.micSwitchHelp')}</span>
              </div>
            </div>
            <button type="button" onClick={() => void pressMic(!status.mic_muted)} disabled={busy}
              aria-describedby="reachy-mic-state reachy-mic-help"
              className={`min-h-12 w-full sm:w-auto px-5 py-3 rounded-xl font-semibold disabled:opacity-50 flex items-center justify-center gap-2 ${
                status.mic_muted ? 'bg-[#0057B8] text-white' : 'border border-[#0057B8] bg-white text-[#0057B8]'}`}>
              {micPending && <Loader2 className="w-4 h-4 shrink-0 animate-spin" />}
              {t(micPending ? 'reachy.micApplying' : status.mic_muted ? 'reachy.micTurnOn' : 'reachy.micTurnOff')}
            </button>
            {micNotice === 'applied' && <p role="status" className="text-sm text-green-700">{t('reachy.micApplied')}</p>}
            {micNotice === 'saved' && <p role="status" className="text-sm text-blue-800">{t('reachy.micSaved')}</p>}
            {micApplying && !micPending && <p role="status" className="text-xs text-amber-800">{t('reachy.micApplying')}</p>}
            {micAtZero && !micPending && <p role="status" className="text-xs text-amber-800">{t('reachy.micAtZero')}</p>}
          </div>
          <label className="flex items-start gap-3 rounded-xl bg-gray-50 p-4">
            <input type="checkbox" className="mt-1 w-5 h-5" checked={checkins} disabled={busy}
              onChange={event => void toggleCheckins(event.target.checked)} />
            <span>
              <span className="block text-sm font-medium text-gray-900">{t('reachy.checkins')}</span>
              <span className="block text-xs text-gray-500 mt-1">{t('reachy.checkinsHelp')}</span>
            </span>
          </label>
          {(checkins || memory) && (
            <label className="flex items-start gap-3 rounded-xl bg-gray-50 p-4">
              <input type="checkbox" className="mt-1 w-5 h-5" checked={memory} disabled={busy}
                onChange={event => { setMemoryNoticeTop(false); void toggleMemory(event.target.checked); }} />
              <span>
                <span className="block text-sm font-medium text-gray-900">{t('memory.switch')}</span>
                <span className="block text-xs text-gray-500 mt-1">{t('memory.switchHelp')}</span>
              </span>
            </label>
          )}
          {!memoryNoticeTop && memoryNoticeView}
          {checkins && status.alert_contacts === 0 && (
            <p role="alert" className="rounded-xl bg-amber-50 border border-amber-200 p-3 text-sm text-amber-900">
              {t('reachy.noAlertContacts')}
            </p>
          )}
          <form className="rounded-xl bg-gray-50 p-4 space-y-2"
            onSubmit={event => { event.preventDefault(); if (nameDraft !== null) void saveCallName(nameDraft.trim()); }}>
            <label htmlFor="reachy-call-name" className="block text-sm font-medium text-gray-900">{t('reachy.callName')}</label>
            <p id="reachy-call-name-help" className="text-xs text-gray-500">{t('reachy.callNameHelp')}</p>
            <div className="flex flex-col sm:flex-row gap-3">
              <input id="reachy-call-name" type="text" maxLength={40} autoComplete="off" aria-describedby="reachy-call-name-help"
                placeholder={t('reachy.callNamePlaceholder')} value={nameDraft ?? status.call_name ?? ''} disabled={busy}
                onChange={event => { setNameDraft(event.target.value); setNameNotice(null); }}
                className="min-h-12 flex-1 min-w-0 rounded-xl border border-gray-200 bg-white px-4 text-base text-gray-900" />
              <button type="submit" disabled={busy || nameDraft === null} className="min-h-12 px-5 py-3 rounded-xl bg-[#0057B8] text-white font-semibold disabled:opacity-50">
                {t('common.save')}
              </button>
            </div>
            {status.call_name_custom && (
              <button type="button" onClick={() => void saveCallName('')} disabled={busy} className="min-h-12 text-sm text-[#0057B8] underline disabled:opacity-50">
                {t('reachy.callNameReset')}
              </button>
            )}
            {nameNotice === 'invalid' && <p role="alert" className="text-sm text-red-700">{t('reachy.callNameInvalid')}</p>}
            {nameNotice === 'saved' && <p role="status" className="text-sm text-green-700">{t('reachy.callNameSaved')}</p>}
          </form>
          {status.live_voice_test && (
            // Live voice is the default for every check-in while the server's test mode is on: no switch here.
            <div className="rounded-xl bg-gray-50 p-4">
              <span className="block text-sm font-medium text-gray-900">{t('reachy.liveVoice')}</span>
              <span className="block text-xs text-gray-500 mt-1">{t('reachy.liveVoiceHelp')}</span>
            </div>
          )}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <button onClick={sendTestAlert} disabled={busy} className="min-h-12 px-5 py-3 rounded-xl bg-[#0057B8] text-white font-semibold disabled:opacity-50 flex items-center justify-center gap-2">
              <BellRing className="w-4 h-4 shrink-0" />{t('reachy.testAlert')}
            </button>
            <button onClick={sendRobotReminderNow} disabled={busy} className="min-h-12 px-5 py-3 rounded-xl border border-[#0057B8] text-[#0057B8] font-semibold disabled:opacity-50 flex items-center justify-center gap-2">
              {busy ? <Loader2 className="w-4 h-4 shrink-0 animate-spin" /> : <Bot className="w-4 h-4 shrink-0" />}{t('reachy.robotReminderNow')}
            </button>
            <button onClick={sendLineReminderNow} disabled={busy} className="min-h-12 px-5 py-3 rounded-xl border border-green-700 text-green-800 font-semibold disabled:opacity-50 flex items-center justify-center gap-2">
              {busy ? <Loader2 className="w-4 h-4 shrink-0 animate-spin" /> : <BellRing className="w-4 h-4 shrink-0" />}{t('reachy.manualReminderNow')}
            </button>
            {checkins && (
              <button onClick={talkNow} disabled={busy} className="min-h-12 px-5 py-3 rounded-xl border border-[#0057B8] text-[#0057B8] font-semibold disabled:opacity-50 flex items-center justify-center gap-2">
                <MessageCircle className="w-4 h-4 shrink-0" />{t('conversations.talkNow')}
              </button>
            )}
            <button onClick={unpair} disabled={busy} className="min-h-12 px-5 py-3 rounded-xl bg-gray-100 text-gray-700 font-medium disabled:opacity-50 flex items-center justify-center">{t('reachy.unpair')}</button>
          </div>
          <div className="rounded-xl bg-gray-50 p-4 space-y-2">
            <div className="flex flex-col sm:flex-row gap-2">
              <button onClick={sendDemoDose} disabled={busy} aria-describedby="reachy-demo-dose-help" className="min-h-12 w-full sm:w-auto px-5 py-3 rounded-xl border border-[#0057B8] bg-white text-[#0057B8] font-semibold disabled:opacity-50 flex items-center justify-center gap-2">
                {busy ? <Loader2 className="w-4 h-4 shrink-0 animate-spin" /> : <Pill className="w-4 h-4 shrink-0" />}{t('reachy.demoDose')}
              </button>
              <button onClick={stopDemoDose} disabled={busy} className="min-h-12 w-full sm:w-auto px-5 py-3 rounded-xl bg-gray-100 text-gray-700 font-medium disabled:opacity-50 flex items-center justify-center">
                {t('reachy.demoDoseEnd')}
              </button>
            </div>
            <p id="reachy-demo-dose-help" className="text-xs text-gray-500">{t('reachy.demoDoseHelp')}</p>
            {/* Offline, a press queues a task that waits, and the minute job may send family a robot-offline notice. */}
            {!status.online && <p className="text-xs text-amber-800">{t('reachy.demoDoseOffline')}</p>}
            {demoSent && <p role="status" className="rounded-xl bg-blue-50 p-3 text-sm text-blue-800">{t('reachy.demoDoseSent')}</p>}
            {demoEnded && <p role="status" className="rounded-xl bg-blue-50 p-3 text-sm text-blue-800">
              {t(demoEnded === 'stopped' ? 'reachy.demoDoseEnded' : demoEnded === 'cleared' ? 'reachy.demoDoseCleared' : 'reachy.demoDoseNone')}
            </p>}
          </div>
          {testNotice && (
            <p role="status" className="rounded-xl bg-blue-50 p-3 text-sm text-blue-800">
              {testNotice.text ?? t(testNotice.key ?? '', { name: testNotice.name, time: testNotice.time, from: testNotice.from })}
              {testNotice.noDose && checkins && ` ${t('reachy.testAlertTalkInstead', { label: t('conversations.talkNow') })}`}
            </p>
          )}
          {lineReminderNotice && <p role="status" className="rounded-xl bg-green-50 p-3 text-sm text-green-800">{lineReminderNotice}</p>}
          {robotReminderNotice && <p role="status" className="rounded-xl bg-blue-50 p-3 text-sm text-blue-800">{robotReminderNotice}</p>}
        </div>
      )}

      {status?.demo_mode && <DoseResetButton disabled={busy} />}

      {status && consented && (
        <button onClick={withdraw} disabled={busy} className="block text-sm text-red-700 underline py-2 disabled:opacity-50">{t('reachy.withdraw')}</button>
      )}

      {error && <p role="alert" className="rounded-xl bg-red-50 p-3 text-sm text-red-700">{t(error)}</p>}
    </section>
  );
}
