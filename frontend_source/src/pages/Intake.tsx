// Intake.tsx: the camera page.
//
// ONE RULE for what it says about a dose, because a dose shown as open that was taken can be swallowed twice, and one shown
// as taken that was not is never taken:
// 1. Whether a dose is taken, open or skipped comes only from the server's list, read after the newest change. An answer
//    changes what is shown of a dose only for the session on the screen now; every other answer, a late one or none at all,
//    only has the list read again.
// 2. Every request that may change a dose ends: without an answer it is given up. It may still be done later, so a list that
//    shows the dose open is no proof: the same request is sent once more, and only an answer, or the list that shows the
//    change, lets the dose go.
// 3. Until then the page says that it does not know, and offers to look again, never to take it.
// hooks/useDoseList.ts keeps it: this page cannot write the list. Guards: tests/web-owners.unit.ts, and for every kind of
// request `late`, `never`, `failed` and `again` in tests/intake-page.spec.ts.
import { useCallback, useEffect, useRef, useState } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';
import { useTranslation } from 'react-i18next';
import DoseBadge from '../components/DoseBadge';
import CameraFrame from '../components/intake/CameraFrame';
import ChooseDose from '../components/intake/ChooseDose';
import UnknownDose from '../components/intake/UnknownDose';
import Badge from '../components/ui/Badge';
import Button from '../components/ui/Button';
import Card, { Fact, Panel } from '../components/ui/Card';
import { ConfirmWindow } from '../components/ui/Dialog';
import Disc from '../components/ui/Disc';
import { PageTitle } from '../components/ui/Heading';
import Notice from '../components/ui/Notice';
import { Empty, Failed, Loading } from '../components/ui/States';
import { Steps } from '../components/ui/Steps';
import { dayPlan } from '../lib/day-plan';
import { doseAmount, takenWords } from '../lib/dose-words';
import { timeWords } from '../lib/when-words';
import { normalizeScheduleTime } from '../lib/when-taken';
import { ApiError, fetchReachyStatus, queueReachyTask } from '../lib/reachy-api';
import { CHANGED_SINCE, clockTime, blockMessage, blockOf, doseRefusal, dueDose, forgetRefusals, isOpen, refusalMessage, rememberRefusal } from '../lib/doses';
import { ask, useDoseList, type DoseStatus, type IntakeItem } from '../hooks/useDoseList';
import { useMenuAway } from '../hooks/useMenuAway';
import { useNow } from '../hooks/useNow';
import { useOverdoseProtection } from '../hooks/useOverdoseProtection';
import { DOSE_SETTLE_MS, useSettled } from '../hooks/useSettled';

interface Candidate {
  event_id: string;
  decision: 'confirmed' | 'uncertain';
  confidence: number;
  ready: boolean;
}

interface MonitorStatus {
  session_id: string;
  generation: string;
  name: string;
  intk_id: number;
  frame_seq: number;
  identity_status: string;
  identity_distance: number | null;
  emotion: { emotion_type: string; emotion_score: number; probabilities: Record<string, number> } | null;
  /** The face was last scored with the mouth covered: still analysed for the dose, not shown live. */
  emotion_occluded?: boolean;
  detector:{ stage: string; decision: string; event_confidence: number } | null;
  candidate: Candidate | null;
  recorded: { event_id: string; status: string; emotion_id?: number } | null;
}

interface WorkerResult {
  type: string;
  frame_seq: number;
  generation: string;
  timestamp: number;
  width: number;
  height: number;
  faces: unknown[];
  hands: unknown[];
  poses: unknown[];
  error?: string;
}

const MAX_FRAME_WIDTH = 640;
const MAX_FRAME_HEIGHT = 480;
/** An error is kept as its key, so it follows the page's language; a dose the server refused is kept in words. */
const KEY = /^(intake|intakePage|reachy)\.\w+$/;
const FRAME_ERROR = 'intakePage.frameUnavailable';
const CHECK_ERROR = 'intakePage.checkFailed';
const ANSWER_ERROR = 'intakePage.answerFailed';
const RECORD_ERROR = 'intakePage.recordFailed';
/** The server's answers that say more than "it failed". Anything else is said in the page's words for that step. */
const SERVER_SAYS: Record<string, string> = {
  busy_other_client: 'reachy.busyOtherClient',
  ...CHANGED_SINCE,
  'No pills remain for this medication': 'intake.cannotTake',
  'This medication was just recorded': 'intakePage.justRecorded',
  'Selected dose is no longer available': 'intakePage.doseGone',
  'Dose is unavailable or does not belong to this account': 'intakePage.doseGone',
};

const JSON_POST = (body: object): RequestInit => ({ method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });

/** Tells the server that a session is over. Once it has answered, nothing of that session can record a dose any more. */
const endSession = (session: MonitorStatus) =>
  ask('/api/intake/monitor/end', JSON_POST({ session_id: session.session_id, generation: session.generation }));

/** What the detector is watching for, in words. It sees a hand and a mouth, never a pill: no text may say more. */
function detectorKey(stage: string | undefined, engineReady: boolean): string {
  if (!engineReady) return 'intakePage.loadingModels';
  switch (stage) {
    case 'WAITING_FOR_PEARL': return 'intakePage.waitingFace';
    case 'APPROACHING': return 'intakePage.approaching';
    case 'AT_MOUTH': return 'intakePage.atMouth';
    case 'OCCLUDED': return 'intakePage.occluded';
    case 'WITHDRAWING': return 'intakePage.withdrawing';
    default: return 'intakePage.waitingMovement';
  }
}

const STEPS = [
  { key: 'stepChoose', icon: 'medication' }, { key: 'stepWatch', icon: 'videocam_fill' },
  { key: 'stepConfirm', icon: 'help' }, { key: 'stepDone', icon: 'check_circle' },
] as const;
const IDENTITIES = ['searching', 'verifying', 'verified', 'mismatch', 'ambiguous'];

export default function Intake() {
  const params = useParams();
  const [searchParams] = useSearchParams();
  const highlight = params.medicationId || searchParams.get('med');
  const doseParam = searchParams.get('intake');
  const startNow = searchParams.get('start') === '1';
  const list = useDoseList();
  const { items, recent, refresh, settle, change: changeDose } = list;
  const [active, setActive] = useState<IntakeItem | null>(null);
  const [status, setStatus] = useState<MonitorStatus | null>(null);
  const [cameraReady, setCameraReady] = useState(false);
  const [engineReady, setEngineReady] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const { t, i18n } = useTranslation();
  // Ticks, so a row's camera and Reachy buttons appear once its dose becomes due.
  const clockNow = useNow();
  // Null while loading; doses are checked as if it were on until then.
  const protection = useOverdoseProtection();
  const guarded = protection !== false;
  const [reachyPaired, setReachyPaired] = useState(false);
  const [reachyNotice, setReachyNotice] = useState('');
  // "I have taken it" pressed for a dose and not yet confirmed; the dose that was recorded that way; the one record that the
  // open question would take back.
  const [claimed, setClaimed] = useState<number | null>(null);
  const [done, setDone] = useState<IntakeItem | null>(null);
  const [undoing, setUndoing] = useState<{ event_id: string; dose: IntakeItem | undefined; recorded_at: string | null } | null>(null);
  const front = useRef<HTMLHeadingElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const workerRef = useRef<Worker | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const sessionRef = useRef<MonitorStatus | null>(null);
  const sequenceRef = useRef(0);
  const workerBusyRef = useRef(false);
  const landmarkBusyRef = useRef(false);
  const visionBusyRef = useRef(false);
  const lastVisionRef = useRef(0);
  const blobRef = useRef<{ sequence: number; promise: Promise<Blob | null> } | null>(null);
  const latestStatusFrameRef = useRef(0);
  const latestStatusRef = useRef<MonitorStatus | null>(null);
  const lastRecordedEventRef = useRef<string | null>(null);
  const autoStartedRef = useRef(false);
  const frameFailureRef = useRef({ count: 0, lastReportedAt: 0 });
  const frameRetryAfterRef = useRef(0);
  // The dose of the running session, for what arrives with a camera frame.
  const activeRef = useRef<IntakeItem | null>(null);
  // Another number with every session that is begun or ended. An answer that was asked for at an earlier number is late:
  // it changes neither the medicine on the page nor its session.
  const turnRef = useRef(0);
  const startingRef = useRef(false);

  const reportFrameError = useCallback((cause: unknown) => {
    const failure = frameFailureRef.current;
    failure.count += 1;
    const now = Date.now();
    frameRetryAfterRef.current = now + Math.min(1000, 100 * (2 ** Math.min(failure.count - 1, 3)));
    // A camera allocation/read failure is recoverable. Keep retrying, but do
    // not turn a transient browser resource limit into a render/error loop.
    if (failure.count === 1 || now - failure.lastReportedAt >= 5000) {
      failure.lastReportedAt = now;
      setError(FRAME_ERROR);
    }
    void cause;
  }, []);

  const clearFrameError = useCallback(() => {
    const failure = frameFailureRef.current;
    if (!failure.count) return;
    failure.count = 0;
    frameRetryAfterRef.current = 0;
    setError((current) => current === FRAME_ERROR ? '' : current);
  }, []);

  const releaseResources = useCallback(() => {
    if (timerRef.current) clearInterval(timerRef.current);
    timerRef.current = null;
    workerRef.current?.terminate();
    workerRef.current = null;
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    if (videoRef.current) videoRef.current.srcObject = null;
    workerBusyRef.current = false;
    landmarkBusyRef.current = false;
    visionBusyRef.current = false;
    blobRef.current = null;
    frameFailureRef.current = { count: 0, lastReportedAt: 0 };
    frameRetryAfterRef.current = 0;
  }, []);

  useEffect(() => {
    let active = true;
    fetchReachyStatus().then(status => { if (active) setReachyPaired(status.paired); }, () => undefined);
    return () => { active = false; };
  }, []);

  /**
   * An error for the person. A dose the server refused (not due, too soon, daily maximum, missed) gets the server's
   * sentence, and the refusal is kept so the dose's buttons say it before the next try. Anything else is a key:
   * `fallback` unless the server or the browser said something the person can use.
   */
  const describe = useCallback((cause: unknown, fallback: string, medId?: number | null) => {
    const refusal = cause instanceof ApiError ? doseRefusal(cause.body) : null;
    if (refusal) {
      rememberRefusal(refusal, medId);
      return refusalMessage(refusal, t, i18n.language);
    }
    if (cause instanceof DOMException && cause.name === 'NotAllowedError') return 'intake.cameraDenied';
    return (cause instanceof ApiError && SERVER_SAYS[cause.message]) || fallback;
  }, [t, i18n.language]);

  /** Says what went wrong with a dose, with its name once the page is busy with something else. */
  const failed = (cause: unknown, fallback: string, item: Pick<IntakeItem, 'name' | 'med_id'> | undefined, turn: number) => {
    const words = describe(cause, fallback, item?.med_id);
    setError(turn === turnRef.current || !item ? words
      : t('intakePage.identity', { name: item.name, state: KEY.test(words) ? t(words) : words }));
  };

  const startWithReachy = async (item: IntakeItem) => {
    const turn = turnRef.current;
    setError('');
    try {
      await queueReachyTask(item.id);
      setReachyNotice(t('reachy.taskQueued', { name: item.name }));
    } catch (cause) {
      failed(cause, 'intakePage.reachyFailed', item, turn);
    }
  };

  useEffect(() => () => {
    turnRef.current += 1;
    releaseResources();
    if (sessionRef.current) void endSession(sessionRef.current).catch(() => undefined);
    sessionRef.current = null;
  }, [releaseResources]);

  const stop = useCallback(() => {
    const session = sessionRef.current, dose = activeRef.current;
    turnRef.current += 1;
    sessionRef.current = null;
    activeRef.current = null;
    releaseResources();
    setError((current) => current === CHECK_ERROR ? '' : current);
    setActive(null);
    setStatus(null);
    setCameraReady(false);
    setEngineReady(false);
    // A picture on its way can still record the dose until the server has ended the session.
    if (session) changeDose({ id: dose?.id, send: () => endSession(session), saved: (status) => status === 'taken' });
    else void settle(dose?.id);
  }, [changeDose, releaseResources, settle]);

  const acceptStatus = (next: MonitorStatus, session: MonitorStatus) => {
    if (sessionRef.current?.generation !== session.generation) {
      if (next.recorded) void refresh();
      return;
    }
    // Landmark and image requests can complete in a different order. Keep a
    // response from an older frame from moving the UI back to an earlier state.
    if (next.frame_seq < latestStatusFrameRef.current) return;
    if (next.frame_seq === latestStatusFrameRef.current && latestStatusRef.current?.recorded && !next.recorded) return;
    latestStatusFrameRef.current = next.frame_seq;
    latestStatusRef.current = next;
    setStatus(next);
    setError((current) => current === CHECK_ERROR ? '' : current);   // one picture was lost, the next ones arrive
    const recordedEventId = next.recorded?.status === 'taken' ? next.recorded.event_id : null;
    if (recordedEventId && lastRecordedEventRef.current !== recordedEventId) {
      lastRecordedEventRef.current = recordedEventId;
      setError((current) => current === ANSWER_ERROR || current === RECORD_ERROR ? '' : current);
      void settle(next.intk_id);
    }
  };

  /** A frame request failed. If the server refused to record the dose (e.g. taken too soon after the last one),
   * say why and end the session: the camera cannot record this dose. */
  const frameRefused = (cause: unknown, fallback: string) => {
    const refused = cause instanceof ApiError && doseRefusal(cause.body) !== null;
    setError(describe(cause, fallback, activeRef.current?.med_id));
    if (refused) stop();
  };

  const sendVision = async (session: MonitorStatus, sequence: number, blob: Blob) => {
    if (visionBusyRef.current) return;
    visionBusyRef.current = true;
    try {
      const body = new FormData();
      body.append('session_id', session.session_id);
      body.append('generation', session.generation);
      body.append('frame_seq', String(sequence));
      body.append('file', blob, 'frame.jpg');
      const result = await ask<MonitorStatus>('/api/intake/monitor/vision', { method: 'POST', body });
      acceptStatus(result, session);
    } catch (cause) {
      if (sessionRef.current?.generation === session.generation) frameRefused(cause, CHECK_ERROR);
    } finally {
      visionBusyRef.current = false;
    }
  };

  const handleResult = async (message: WorkerResult, session: MonitorStatus) => {
    workerBusyRef.current = false;
    if (message.type === 'error') {
      reportFrameError(message.error);
      return;
    }
    if (message.type !== 'result' || message.generation !== session.generation ||
        sessionRef.current?.generation !== session.generation) return;
    landmarkBusyRef.current = true;
    try {
      const result = await ask<MonitorStatus>('/api/intake/monitor/landmarks', JSON_POST({
        session_id: session.session_id, generation: session.generation,
        frame_seq: message.frame_seq, timestamp: message.timestamp,
        width: message.width, height: message.height,
        faces: message.faces, hands: message.hands, poses: message.poses,
      }));
      acceptStatus(result, session);
      const pending = blobRef.current;
      if (pending?.sequence === message.frame_seq) {
        blobRef.current = null;
        const blob = await pending.promise;
        if (blob && sessionRef.current?.generation === session.generation) {
          void sendVision(session, message.frame_seq, blob);
        }
      }
    } catch (cause) {
      if (sessionRef.current?.generation === session.generation) frameRefused(cause, CHECK_ERROR);
    } finally {
      landmarkBusyRef.current = false;
    }
  };

  const tick = async (session: MonitorStatus) => {
    const video = videoRef.current;
    if (sessionRef.current?.generation !== session.generation || !video ||
        video.readyState < 2 || workerBusyRef.current || landmarkBusyRef.current ||
        Date.now() < frameRetryAfterRef.current) return;
    const worker = workerRef.current;
    const canvas = canvasRef.current;
    if (!worker || !canvas) return;
    workerBusyRef.current = true;
    try {
      // Read a bounded frame from one reusable canvas. Transferring the pixel
      // buffer keeps at most one frame in flight and avoids allocating an
      // ImageBitmap for every timer tick (which can fail on mobile browsers).
      const context = canvas.getContext('2d', { alpha: false, willReadFrequently: true });
      if (!context) throw new Error('Camera canvas is unavailable');
      const sourceWidth = video.videoWidth || video.clientWidth || MAX_FRAME_WIDTH;
      const sourceHeight = video.videoHeight || video.clientHeight || MAX_FRAME_HEIGHT;
      const scale = Math.min(1, MAX_FRAME_WIDTH / sourceWidth, MAX_FRAME_HEIGHT / sourceHeight);
      const width = Math.max(1, Math.round(sourceWidth * scale));
      const height = Math.max(1, Math.round(sourceHeight * scale));
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
      context.drawImage(video, 0, 0, width, height);
      const sequence = ++sequenceRef.current;
      const now = performance.now();
      const captureVision = !visionBusyRef.current && now - lastVisionRef.current >= 200;
      const pixels = context.getImageData(0, 0, width, height);
      worker.postMessage(
        { type: 'frame', frame_data: pixels.data.buffer, width, height,
          frame_seq: sequence, generation: session.generation, timestamp: now },
        [pixels.data.buffer]
      );
      // Register the JPEG only after the worker owns the frame successfully;
      // a failed post cannot leave an orphaned blob waiting for a result.
      if (captureVision) {
        blobRef.current = { sequence, promise: new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', .75)) };
        lastVisionRef.current = now;
      }
      clearFrameError();
    } catch (cause) {
      workerBusyRef.current = false;
      reportFrameError(cause);
    }
  };

  const start = async (item: IntakeItem) => {
    if (startingRef.current || sessionRef.current) return;
    const turn = ++turnRef.current;
    startingRef.current = true;
    setLoading(true);
    setError('');
    setActive(item);
    activeRef.current = item;
    latestStatusFrameRef.current = 0;
    latestStatusRef.current = null;
    lastRecordedEventRef.current = null;
    try {
      const session = await ask<MonitorStatus>('/api/intake/monitor/start', JSON_POST({ intk_id: item.id }));
      if (turn !== turnRef.current) {   // stopped meanwhile: no camera may run behind the list
        void endSession(session).catch(() => undefined);
        return;
      }
      sessionRef.current = session;
      latestStatusFrameRef.current = session.frame_seq;
      latestStatusRef.current = session;
      setStatus(session);
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: false, video: { facingMode: 'user', width: { ideal: 640 }, height: { ideal: 480 } },
      });
      if (turn !== turnRef.current) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      streamRef.current = stream;
      if (!videoRef.current) throw new Error('Camera view is unavailable');
      videoRef.current.srcObject = stream;
      await videoRef.current.play();
      if (turn !== turnRef.current) return;
      setCameraReady(true);
      // The MediaPipe WASM loader uses importScripts, so this must stay a
      // classic worker. Vite emits this worker as an IIFE bundle.
      const worker = new Worker(new URL('../workers/monitorWorker.ts', import.meta.url));
      workerRef.current = worker;
      worker.onmessage = (event: MessageEvent<WorkerResult>) => {
        if (turn !== turnRef.current) return;
        if (event.data.type === 'ready') {
          setEngineReady(true);
          timerRef.current = setInterval(() => void tick(session), 66);
        } else if (event.data.type === 'error') {
          setError('intakePage.cameraFailed');
          void stop();
        } else {
          void handleResult(event.data, session);
        }
      };
      worker.onerror = () => {
        if (turn !== turnRef.current) return;
        setError('intakePage.cameraFailed');
        void stop();
      };
      worker.postMessage({ type: 'init' });
    } catch (cause) {
      if (turn !== turnRef.current) return;
      setError(describe(cause, 'intakePage.startFailed', item.med_id));
      stop();
    } finally {
      startingRef.current = false;
      setLoading(false);
    }
  };

  // Medication cards can request an immediate camera session. Resolve the
  // highlighted medication to an existing due row (nearest to its time; never
  // one that is not due yet or missed past halfway to the next), or ask the backend
  // for a locked pending row at the current time when no scheduled dose is due or
  // the medication is unscheduled; the backend may refuse that too (too soon, daily maximum).
  // The Today screen opens one exact scheduled dose (?intake=<intk_id>&start=1).
  // Both wait for the protection switch: with it off, a dose that is not due yet may start.
  useEffect(() => {
    if (!startNow || !doseParam || autoStartedRef.current || active || loading || items.length === 0
        || protection === null) return;
    autoStartedRef.current = true;
    const dose = items.find((item) => String(item.id) === doseParam);
    if (dose && isOpen(dose) && dose.pills_remaining > 0) {
      const block = blockOf(dose, items, Date.now(), protection);
      if (block) setError(blockMessage(block, dose, t, i18n.language));
      else void start(dose);
    } else {
      setError('intakePage.doseGone');
    }
  }, [active, doseParam, items, loading, protection, start, startNow, t, i18n.language]);

  useEffect(() => {
    if (!startNow || doseParam || !highlight || autoStartedRef.current || active || loading || protection === null) return;
    const medId = Number(highlight);
    if (!Number.isInteger(medId) || medId <= 0) {
      autoStartedRef.current = true;
      setError('intakePage.medicineMissing');
      return;
    }
    const due = dueDose(items.filter((item) => item.med_id === medId && item.pills_remaining > 0), Date.now(), protection);
    autoStartedRef.current = true;
    if (due) {
      void start(due);
      return;
    }
    const turn = turnRef.current;
    void ask<IntakeItem>(`/api/medications/${medId}/intake-now`, { method: 'POST', headers: { 'Content-Type': 'application/json' } })
      .finally(() => void refresh())   // it may have made a dose
      // Another medicine may have been chosen meanwhile.
      .then((item) => (turn === turnRef.current ? start(item) : undefined), (cause) => {
        const words = describe(cause, 'intakePage.prepareFailed', medId);
        if (turn === turnRef.current) setError(words);
      });
  }, [active, describe, highlight, items, loading, protection, refresh, start, startNow]);

  /** Every request that changes a dose goes through here. `answered` is for the session on the screen. What went wrong is said
   *  when the server refused it; when nobody knows, the dose itself says so, where it stands. */
  const change = <T,>(dose: IntakeItem | undefined, send: () => Promise<T>, saved: (status: DoseStatus) => boolean, fallback: string,
    { answered, refused, over }: { answered?: (answer: T) => void; refused?: () => void; over?: (became: boolean | null) => void } = {}) => {
    const turn = turnRef.current;
    changeDose({
      id: dose?.id, saved,
      send: () => send().then((answer) => { if (turn === turnRef.current) answered?.(answer); }),
      over: (became, refusal) => {
        if (became === false || (became === null && (refusal || !dose))) failed(refusal, fallback, dose, turn);
        if (became === false && refusal && doseRefusal(refusal.body) && turn === turnRef.current) refused?.();
        over?.(became);
      },
    });
  };

  const outcome = (dose: IntakeItem, eventId: string, choice: 'taken_confirmed' | 'not_taken') => {
    const session = sessionRef.current;
    if (!session) return;
    change(dose, () => ask<MonitorStatus>('/api/intake/monitor/outcome', JSON_POST({
      session_id: session.session_id, generation: session.generation, event_id: eventId, outcome: choice,
    // "No" leaves the dose as it was: it was saved when the camera no longer asks.
    })), (status) => (choice === 'taken_confirmed' ? status === 'taken' : latestStatusRef.current?.candidate?.event_id !== eventId), ANSWER_ERROR, {
      answered: (answer) => acceptStatus(answer, session),
      // "Yes, taken" was refused (e.g. too soon after the last dose): this session cannot record it.
      refused: stop,
    });
  };

  const manual = (dose: IntakeItem) => change(dose, () => ask('/api/intake/record', JSON_POST({ intk_id: dose.id, detection_method: 'manual' })),
    (status) => status === 'taken', RECORD_ERROR, {
      answered: () => {
        if (latestStatusRef.current?.recorded?.status === 'taken') return;   // the camera was first: its card stays
        stop();
        setDone(dose);
      },
    });

  const skip = (dose: IntakeItem) => change(dose, () => ask(`/api/medications/intake/${dose.id}`, {
    method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ status: 'skipped' }),
  }), (status) => status === 'skipped', 'intakePage.skipFailed');

  /** Takes back exactly the record that was asked about. */
  const undo = ({ event_id, dose }: NonNullable<typeof undoing>) => change(dose, () => ask('/api/intake/monitor/undo', JSON_POST({ event_id })),
    (status) => status !== undefined && status !== 'taken', 'intakePage.undoFailed', {
      over: (became) => {
        if (became === false) return;
        // With that dose gone, a gap or daily maximum the server reported may no longer hold.
        forgetRefusals();
        // The session that recorded it ends, also when nobody knows; one of another dose runs on.
        if (sessionRef.current && latestStatusRef.current?.recorded?.event_id === event_id) stop();
      },
    });

  const candidate = status?.candidate;
  const listed = active && items.find((item) => item.id === active.id);
  // Recorded by the session on the screen, or the list says so (an answer that was lost on its way back).
  const recorded = active !== null && ((status?.recorded?.status === 'taken' && status.intk_id === active.id)
    || (listed?.status === 'taken' && !list.isWaiting(active.id)));
  const unknown = active !== null && !recorded && list.isUnknown(active.id);
  const unknowns = items.filter((item) => list.isUnknown(item.id));
  const looking = (some: IntakeItem[]) => list.state === 'reading' || some.some((item) => list.isWaiting(item.id));
  const name = status?.name || t('intakePage.you');
  const identity = IDENTITIES.includes(status?.identity_status ?? '') ? status?.identity_status : 'searching';
  const verified = identity === 'verified';
  const question = candidate?.ready && !recorded && candidate.decision === 'uncertain' ? candidate : null;
  const step = active ? (recorded ? 3 : question || claimed === active.id ? 2 : 1) : done ? 3 : 0;

  // A shaking hand taps twice. "Yes, taken" comes up where "I have taken it" was just pressed, "close the camera" where "not yet"
  // was, "start the camera" where 小慈 was asked to come, and the window's "undo" under the button that opens it: for a moment
  // none of them does anything.
  const ready = useSettled(`${step} ${active?.id ?? ''} ${reachyNotice}`, DOSE_SETTLE_MS);

  // What comes next stands at the top of the page: a phone may have been scrolled to the buttons below the picture.
  useEffect(() => {
    if (step === 1) window.scrollTo({ top: 0 });
    if (step < 2) return;
    front.current?.focus({ preventScroll: true });
    front.current?.scrollIntoView({ block: 'center' });
  }, [step]);

  // The camera watches until the dose is recorded or the person ends it: until then one wrong tap would stop it.
  useMenuAway(loading || (active !== null && !recorded));

  const begin = (item: IntakeItem) => { setClaimed(null); setDone(null); setReachyNotice(''); void start(item); };
  const seen = !engineReady ? t('intakePage.loadingModels') : recorded ? t('intakePage.recorded')
    : candidate?.ready ? t('intakePage.movementSeen') : verified ? t(detectorKey(status?.detector?.stage, engineReady), { name }) : t(`intakePage.${identity}`);
  const facts = (dose: IntakeItem) => [doseAmount(dose, t), dose.scheduled_time ? timeWords(t, clockTime(dose.scheduled_time)) : ''].filter(Boolean).join(' · ');
  const doses = dayPlan(items.map((item) => ({ ...item, taken_at: item.taken_at ?? null, schedule_time: normalizeScheduleTime(item.schedule_time) })), clockNow, guarded).flatMap((slot) => slot.doses);
  // The success card speaks of one dose: its name, its saved time and pills once the list was read again, its own undo.
  const ended = active && recorded ? active : done;
  const saved = ended && items.find((item) => item.id === ended.id && item.status === 'taken' && item.taken_at);
  const recentDose = recent ? items.find((item) => item.id === recent.intk_id) : undefined;
  const dayAndTime = (value: string) => `${new Date(value).toLocaleDateString(i18n.language, { month: 'long', day: 'numeric' })} ${clockTime(value)}`;
  const undoButton = (record: NonNullable<typeof undoing>) => (
    <Button look="leave" icon="undo" onClick={() => setUndoing(record)} className="w-full low:col-span-2">{t('intakePage.undo')}</Button>
  );
  const stopButton = <Button asleep={!ready} onClick={stop} className="w-full">{t('intakePage.end')}</Button>;

  const recordedCard = ended && (
    <Card as="article" raised className={`gap-gutter-lg text-center low:gap-gutter-md low:p-gutter-md ${active ? 'order-1 lg:order-2' : 'mx-auto w-full max-w-xl'}`}>
      <div className="flex flex-col items-center gap-gutter-md">
        {/* On Kebbi's low screen the badge says it, and the last button has the room */}
        <div className="low:hidden"><Disc icon="check_circle_fill" tone="full" size="lg" /></div>
        <div className="flex flex-col items-center gap-gutter-sm">
          <h2 ref={front} tabIndex={-1} className="font-headline text-headline-lg text-balance text-on-surface focus:outline-none">{t('intakePage.recorded')}</h2>
          <p className="font-title text-title-lg text-on-surface [overflow-wrap:anywhere]">{ended.name}</p>
          <div className="flex flex-col items-center gap-gutter-sm low:flex-row low:flex-wrap low:justify-center">
            <DoseBadge state="taken">{takenWords([{ taken_at: saved?.taken_at ?? null }], t)}</DoseBadge>
            {saved && <p className="font-body text-body-lg text-on-surface-variant">{t('intakePage.pillsLeft', { n: saved.pills_remaining })}</p>}
          </div>
        </div>
      </div>
      <div className="flex flex-col gap-gutter-sm low:grid low:grid-cols-2">
        <Button look="filled" icon="home_fill" to="/dashboard" className="w-full low:col-span-2">{t('menu.home')}</Button>
        <Button to="/today" className="w-full">{t('intakePage.seeToday')}</Button>
        {active ? <Button onClick={stop} className="w-full">{t('intakePage.anotherStop')}</Button>
          : <Button onClick={() => setDone(null)} className="w-full">{t('intakePage.another')}</Button>}
        {active && status?.recorded && undoButton({ event_id: status.recorded.event_id, dose: active, recorded_at: saved?.taken_at ?? null })}
      </div>
    </Card>
  );

  return (
    <div className="mx-auto flex max-w-xl flex-col gap-section lg:max-w-none">
      <div className="flex flex-col gap-gutter-sm">
        <PageTitle badge={active && cameraReady ? <Badge tone="fine" dot>{t('intakePage.cameraOn')}</Badge>
          : <Badge tone="quiet" icon="videocam_off">{t('intakePage.cameraOff')}</Badge>}>
          {t('intakePage.title')}
        </PageTitle>
        <Steps label={t('intakePage.steps')} now={step} steps={STEPS.map(({ key, icon }) => ({ label: t(`intakePage.${key}`), icon }))} />
        {reachyNotice && <Notice role="status" icon="smart_toy" tone="fine">{reachyNotice}</Notice>}
        {error && (
          <Notice role="alert" icon="error" tone="error">{KEY.test(error) ? t(error) : error}</Notice>
        )}
      </div>

      {/* The picture stays in the page while the session runs, whatever stands beside it: the video must not start again. */}
      <div className={active ? 'grid items-start gap-section lg:grid-cols-[7fr_5fr] lg:gap-gutter-lg' : 'hidden'}>
        <CameraFrame ready={cameraReady} clock={clockTime(clockNow)} place={!verified && !recorded} seen={seen}
          className={step > 1 ? 'order-2 lg:order-1' : 'order-1'}>
          <video ref={videoRef} autoPlay playsInline muted className="h-full w-full object-cover" />
        </CameraFrame>

        {active && unknown && (
          <UnknownDose names={[active.name]} busy={looking([active])} onLook={list.look} className="order-1 lg:order-2">{stopButton}</UnknownDose>
        )}

        {active && !unknown && step === 1 && (
          <Card as="article" raised className="order-2">
            <div className="flex flex-col gap-gutter-xs">
              <p className="font-label text-label-md text-on-surface-variant">{t('intakePage.recording')}</p>
              <h2 className="font-headline text-headline-md text-on-surface [overflow-wrap:anywhere]">{active.name}</h2>
              <p className="font-body text-body-lg text-on-surface-variant">{facts(active)}</p>
            </div>
            {/* On Kebbi's low screen both buttons come first; a warning stays above them */}
            <Panel className="low:order-1">
              <Fact icon="tips_and_updates">{t('intakePage.how')}</Fact>
            </Panel>
            <div className="flex flex-col gap-gutter-sm low:order-1">
              {verified && <Fact icon="check_circle">{t('intakePage.identity', { name, state: t('intakePage.verified') })}</Fact>}
              <Fact icon="face">{status?.emotion
                ? t('intakePage.expression', { mood: t(`emotion.${status.emotion.emotion_type.toLowerCase()}`), percent: Math.round(status.emotion.emotion_score * 100) })
                : status?.emotion_occluded ? t('doseEmotion.liveCovered') : t('doseEmotion.liveUnavailable')}</Fact>
              <Fact icon="inventory_2">{t('intakePage.pillsLeft', { n: active.pills_remaining })}</Fact>
            </div>
            {active.warning && <Notice icon="warning" tone="look">{active.warning}</Notice>}
            <div className="flex flex-col gap-gutter-sm">
              <Button look="filled" icon="check_circle" onClick={() => setClaimed(active.id)} className="w-full">{t('intakePage.manual')}</Button>
              {stopButton}
            </div>
          </Card>
        )}

        {active && !unknown && step === 2 && (
          <Card as="article" raised edge="now" className="order-1 gap-gutter-lg text-center lg:order-2">
            <div className="flex flex-col items-center gap-gutter-md">
              <div className="low:hidden"><Disc icon="medication_liquid_fill" tone="fine" size="lg" /></div>
              <div className="flex flex-col gap-gutter-xs">
                <h2 ref={front} tabIndex={-1} className="font-headline text-headline-lg text-balance text-on-surface focus:outline-none">{t('intakePage.didYouTake')}</h2>
                <p className="font-title text-title-lg text-on-surface [overflow-wrap:anywhere]">{active.name}</p>
                <p className="font-body text-body-lg text-on-surface-variant">{facts(active)}</p>
              </div>
            </div>
            <div className="flex flex-col gap-gutter-sm">
              <Button look="dose" icon="done_all" busy={list.isWaiting(active.id)} asleep={!ready}
                onClick={() => (question ? outcome(active, question.event_id, 'taken_confirmed') : manual(active))}>
                {t('intakePage.yesTaken')}
              </Button>
              <Button disabled={list.isWaiting(active.id)} asleep={!ready} className="min-h-[56px] w-full"
                onClick={() => { setClaimed(null); if (question) outcome(active, question.event_id, 'not_taken'); }}>
                {t(question ? 'intakePage.notTaken' : 'intakePage.notYet')}
              </Button>
              {stopButton}
            </div>
          </Card>
        )}

        {active && recordedCard}
      </div>

      {!active && !done && unknowns.length > 0 && (
        <UnknownDose names={unknowns.map((item) => item.name)} busy={looking(unknowns)} onLook={list.look} className="mx-auto w-full max-w-xl" />
      )}
      {!active && (done ? recordedCard : list.state === 'reading' ? unknowns.length === 0 && <Loading />
        : list.state === 'failed' ? unknowns.length === 0 && <Failed title={t('intakePage.loadFailed')} onRetry={list.look} />
          : items.length === 0 ? <Empty icon="event_available" title={t('intakePage.none')} action={<Button to="/medications" className="min-h-[56px]">{t('nav.medications')}</Button>} />
            : (
              <ChooseDose doses={doses.filter(({ dose }) => !list.isUnknown(dose.id))} asked={(dose) => (doseParam ? String(dose.id) === doseParam : String(dose.med_id) === highlight)}
                opening={loading} asleep={!ready} waiting={(dose) => list.isWaiting(dose.id)} reachy={reachyPaired} onStart={begin}
                onReachy={(dose) => void startWithReachy(dose)} onSkip={skip} />
            ))}

      {!active && !done && list.state === 'read' && recent && !list.isUnknown(recent.intk_id) && (
        <Card soft aria-labelledby="last-recorded">
          <div className="flex flex-col gap-gutter-xs">
            <h2 id="last-recorded" className="font-label text-label-md text-on-surface-variant">{t('intakePage.lastRecorded')}</h2>
            {recentDose && <p className="font-title text-title-lg text-on-surface [overflow-wrap:anywhere]">{recentDose.name}</p>}
            <p className="font-body text-body-md tabular-nums text-on-surface">{dayAndTime(recent.recorded_at)}</p>
          </div>
          {undoButton({ event_id: recent.event_id, dose: recentDose, recorded_at: recent.recorded_at })}
        </Card>
      )}
      {!active && !done && list.state === 'read' && list.recentUnread && <Notice icon="cloud_off">{t('intakePage.recentUnread')}</Notice>}
      {step < 3 && list.state !== 'failed' && <Notice icon="info">{t('intakePage.intro')}</Notice>}

      {undoing && (
        <ConfirmWindow title={t('intakePage.undoTitle')} yes={t('intakePage.undo')} no={t('intakePage.undoNo')} danger
          onYes={() => { setUndoing(null); undo(undoing); }} onNo={() => setUndoing(null)}>
          {undoing.dose && <p className="text-on-surface">{undoing.dose.name}</p>}
          {undoing.recorded_at && <p className="tabular-nums">{dayAndTime(undoing.recorded_at)}</p>}
          <p>{t('intakePage.undoHelp')}</p>
        </ConfirmWindow>
      )}
      <canvas ref={canvasRef} className="hidden" />
    </div>
  );
}
