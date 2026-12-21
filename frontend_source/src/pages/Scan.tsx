import { useState, useRef, useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { useLocation, useNavigate, useNavigationType, useSearchParams } from 'react-router-dom';
import { getFaceAuthHeaders } from '../lib/face-auth';
import { useMenuAway } from '../hooks/useMenuAway';
import { useNow } from '../hooks/useNow';
import { aiApi } from '../lib/ai-api';
import { fetchWithin } from '../lib/api-deadline';
import { getExpiryStatus } from '../lib/expiry';
import { forgetRefusals } from '../lib/doses';
import {
  activeMedicineOf, cardProblem, courseStart, draftFrom, isoDate, medicinesOf, na, saveErrorKey, sameName, sortDrafts,
} from '../lib/scan';
import type { ActiveMedicine, DraftKind, MedicineDraft, ScanResult, ScannedMedicine } from '../lib/scan';
import {
  BLANK_MEDICINE, cardKey, earlierSaves, hasDoseTimes, isRenewal, isUnanswered, keepSave, lastSave, listDone, paperOf, sameRenewal,
  SCAN, sentBody, sentCards, unansweredCard, waitsForTick,
} from '../lib/scan-cards';
import type { Question } from '../lib/scan-questions';
import { clockTime } from '../lib/scan-words';
import { forgetWantedLineDraft, lineDraftRows, timeLeft, type LineDraftRow } from '../lib/line-drafts';
import { picture } from '../lib/picture';
import { newId } from '../lib/request-id';
import { saveOf, send, setAside, settled, whyWaiting } from '../lib/unanswered';
import DiscardList from '../components/scan/DiscardList';
import LineLists from '../components/scan/LineLists';
import MedicineCheck from '../components/scan/MedicineCheck';
import PhotoStep, { BagPhoto } from '../components/scan/PhotoStep';
import SaveStep from '../components/scan/SaveStep';
import ScanSteps, { type ScanStep } from '../components/scan/ScanSteps';
import Badge from '../components/ui/Badge';
import Button from '../components/ui/Button';
import Card, { Fact } from '../components/ui/Card';
import FoldCard from '../components/ui/FoldCard';
import { PageTitle } from '../components/ui/Heading';
import Notice from '../components/ui/Notice';
import { Loading } from '../components/ui/States';
import { useQuestion } from '../components/ui/useQuestion';

/** What the server says when the photo itself cannot be read: a new photo helps, reading this one again does not. */
const PHOTO_PROBLEMS = ['invalid_image', 'ocr_invalid_response', 'ocr_no_prescription_text', 'ocr_incomplete_schedule'];

function getAuthHeaders(): Record<string, string> {
  return getFaceAuthHeaders();
}

/**
 * The user's active medicines (GET /api/medications made safe): [] for a list that was read and is empty, null when
 * it could not be read (no login, a failed request, a refusal, a body that is not a list). A list that could not be
 * read is never taken for an empty one: that would make every medicine on the paper a new one. With it: why the list
 * could not be read (the refusal's status and detail, or null for no answer), and the day each medicine was added
 * (`created_at`, which activeMedicineOf does not keep).
 */
async function readMedicines(headers: Record<string, string>): Promise<{
  list: ActiveMedicine[] | null; added: Record<number, string>; status: number | null; detail?: unknown;
}> {
  if (!headers.Authorization) return { list: null, added: {}, status: null };
  const { ok, status, body } = await fetchWithin('/api/medications', { headers });
  if (!ok || !Array.isArray(body)) return { list: null, added: {}, status, detail: detailOf(body) };
  const active = body.filter((med) => med && typeof med === 'object' && med.is_active !== false
    && typeof med.id === 'number' && typeof med.name === 'string');
  const added: Record<number, string> = {};
  for (const med of active) {
    const when = new Date(String(med.created_at));
    if (med.created_at && !Number.isNaN(when.getTime())) added[med.id] = isoDate(when);
  }
  return { list: active.map(activeMedicineOf), added, status };
}

/** The reason in the body of a refusal. */
const detailOf = (body: unknown) => (body as { detail?: unknown } | null)?.detail;

/**
 * A short fingerprint of a LINE line's own fields as the reader gave them (not the card's later edits): two FNV-1a
 * passes with different seeds, 16 hex characters. Its position in the list plays no part.
 */
function lineFingerprint(med: ScannedMedicine): string {
  const text = JSON.stringify([med.med_name, med.dosage, med.quantity, med.frequency_text || med.instructions, med.days]);
  const pass = (seed: number) => {
    let hash = seed >>> 0;
    for (let i = 0; i < text.length; i++) hash = Math.imul(hash ^ text.charCodeAt(i), 0x01000193) >>> 0;
    return hash.toString(16).padStart(8, '0');
  };
  return pass(0x811c9dc5) + pass(0x5bd1e995);
}

/** A post's body with the card's token among the paper's facts. */
function withToken<T extends { prescription_meta: Record<string, unknown> }>(body: T, token: string): T {
  return { ...body, prescription_meta: { ...body.prescription_meta, scan_token: token } };
}

/**
 * The day of a medicine's newest refill (GET /api/medications/{id}/supply, newest first): '' when it has none, null
 * when it could not be read.
 */
async function lastRefillDay(id: number, headers: Record<string, string>): Promise<string | null> {
  const { ok, body } = await fetchWithin(`/api/medications/${id}/supply`, { headers });
  if (!ok || !Array.isArray(body)) return null;
  const first: unknown = body[0];
  if (!first || typeof first !== 'object') return '';
  const when = new Date(String((first as { created_at?: unknown }).created_at));
  return Number.isNaN(when.getTime()) ? '' : isoDate(when);
}

/**
 * Scan: a photo of the bag, then each medicine on it checked against the bag, then saved. One step and one medicine at
 * a time; the rules of the cards are lib/scan.ts's, what is asked about one is lib/scan-questions.ts's.
 */
const NO_ANSWERS: ReadonlySet<Question> = new Set();

/** Where the patient is: step 1, a medicine of step 2 (its place in the list), or the list of step 3. */
type Place = 'photo' | number | 'list';

/**
 * One step forward on this page, kept with its entry in the browser's history, so the phone's back button goes one step
 * back instead of leaving the page. `paper`: the photo or LINE list it belongs to; `from`: the place before it; `depth`:
 * how many such entries lie on step 1's own.
 */
interface Step { paper: string; place: Place; from: Place; depth: number }
const stepOf = (state: unknown) => (state as { scan?: Step } | null)?.scan;

export default function Scan() {
  const { t } = useTranslation();
  const now = useNow();
  const videoRef = useRef<HTMLVideoElement>(null);
  const [stream, setStream] = useState<MediaStream | null>(null);
  const [opening, setOpening] = useState(false);
  const [facingMode, setFacingMode] = useState<'environment' | 'user'>('environment');
  const [capturedImage, setCapturedImage] = useState<string | null>(null);
  const [parsing, setParsing] = useState(false);
  const [parsed, setParsed] = useState<ScanResult | null>(null);
  const [drafts, setDrafts] = useState<MedicineDraft[]>([]);
  // The patient's active medicines, which sort the cards (a new bag of one renews it): the last list that was read.
  // The ref holds the same list for code that runs after an await.
  const [medicines, setMedicines] = useState<ActiveMedicine[]>([]);
  const medicinesRef = useRef<ActiveMedicine[]>([]);
  // The day each medicine of that list was added, for a renewal card whose medicine has no refill yet.
  const [addedDays, setAddedDays] = useState<Record<number, string>>({});
  const holdMedicines = (list: ActiveMedicine[], added: Record<number, string>) => {
    medicinesRef.current = list;
    setMedicines(list);
    setAddedDays(added);
  };
  // Each card's token, by the paper's medicine the card was made from (a card keeps that object through every
  // change): sent with the card's post, so the list read afterwards shows whether a post whose answer was lost stored.
  // A LINE list's line has `<list id>:<a fingerprint of the line>` (set by showPaper), the same at every opening and
  // wherever the line stands in the list; a camera scan's card and a card added by hand get a random one.
  const tokensRef = useRef(new WeakMap<ScannedMedicine, string>());
  // Each card's id for the server, which adds one thing once however often it is asked (lib/request-id.ts). What was sent
  // and has had no answer keeps its own (lib/unanswered.ts).
  const requestIdsRef = useRef(new WeakMap<ScannedMedicine, string>());
  const requestIdOf = ({ source }: MedicineDraft) => {
    const id = requestIdsRef.current.get(source) ?? newId();
    requestIdsRef.current.set(source, id);
    return id;
  };
  const tokenOf = (draft: MedicineDraft) => {
    let token = tokensRef.current.get(draft.source);
    if (!token) {
      token = newId();
      tokensRef.current.set(draft.source, token);
    }
    return token;
  };
  /** Whether a card's token is on its own medicine in `list`: the target for a renewal, one of its name otherwise. */
  const storedByToken = (draft: MedicineDraft, list: ActiveMedicine[]) => {
    const token = tokenOf(draft);
    return list.some((med) => med.prescription_meta?.scan_token === token
      && (isRenewal(draft) && draft.renewal ? med.id === draft.renewal.medId : sameName(med.name, draft.name)));
  };
  /**
   * The cards with every one `check` names whose token is on its own medicine set to saved: its post stored, with the
   * values it was sent with.
   */
  const savedByToken = (cards: MedicineDraft[], list: ActiveMedicine[], check: (draft: MedicineDraft, index: number) => boolean) =>
    cards.map((draft, index): MedicineDraft => {
      if (draft.status === 'saved' || !check(draft, index) || !storedByToken(draft, list)) return draft;
      const sent = sentCards(tokenOf(draft));
      sent.forEach(settled);
      return { ...(sent.pop()?.values.draft ?? draft), status: 'saved', include: true, errorKey: undefined };
    });
  /** sortDrafts, but a card without an answer stays as it was sent. */
  const sorted = (cards: MedicineDraft[], list: ActiveMedicine[], result: ScanResult, day: string) =>
    sortDrafts(cards, list, result, day).map((draft, index) => (isUnanswered(cards[index]) ? cards[index] : draft));
  // Raised by every scan or LINE list that loads: a list read for an earlier paper is not applied to this one.
  const loadRef = useRef(0);
  // The newest refill day of each medicine a card would renew ('' when none). A read in flight is kept by its token,
  // so an answer asked for before the entry was dropped is not stored; a read that failed is not kept.
  const [lastRefills, setLastRefills] = useState<Record<number, string>>({});
  const refillAsksRef = useRef(new Map<number, symbol>());
  const forgetRefills = (ids?: number[]) => {
    if (!ids) refillAsksRef.current.clear();
    for (const id of ids ?? []) refillAsksRef.current.delete(id);
    setLastRefills((known) => (ids ? Object.fromEntries(Object.entries(known).filter(([id]) => !ids.includes(Number(id)))) : {}));
  };
  const [parseError, setParseError] = useState('');
  const [photoProblem, setPhotoProblem] = useState(false);
  const [cameraError, setCameraError] = useState(false);
  const [addError, setAddError] = useState('');
  const [saving, setSaving] = useState(false);
  const [lineDrafts, setLineDrafts] = useState<LineDraftRow[]>([]);
  const [lineOpenId, setLineOpenId] = useState<string | null>(null);
  const [lineError, setLineError] = useState('');
  const [lineExpiresAt, setLineExpiresAt] = useState<string | undefined>();
  const discarding = useQuestion<string>();
  /** The LINE list that is open now, for an answer that comes late. */
  const lineOpenRef = useRef<string | null>(null);
  useEffect(() => { lineOpenRef.current = lineOpenId; }, [lineOpenId]);
  const [searchParams, setSearchParams] = useSearchParams();
  const [openingLine, setOpeningLine] = useState(() => searchParams.get('line') !== null);
  useMenuAway(opening || stream !== null || parsing || saving || discarding.busy);   // the way back at the top stays
  const navigate = useNavigate();
  const navigationType = useNavigationType();
  const location = useLocation();
  const [place, setPlace] = useState<Place>('photo');
  // Which photo or LINE list is on screen: a step of the browser's history that belongs to an earlier one leads nowhere.
  const [paper, setPaper] = useState('');
  // The medicines the patient decided about, each with the kind it had then: one the list has turned into something
  // else since (a renewal, the same bag) has to be looked at again.
  const [checked, setChecked] = useState<ReadonlyMap<ScannedMedicine, DraftKind | undefined>>(new Map());
  // What the patient answered about each medicine.
  const [answers, setAnswers] = useState<ReadonlyMap<ScannedMedicine, ReadonlySet<Question>>>(new Map());
  // The list before saving was reached once: from then on there is a way back to it from each medicine.
  const [listed, setListed] = useState(false);
  // Raised when another step or medicine takes the place of the one on screen: it is read from its top, once.
  const [turn, setTurn] = useState(0);
  const readTurnRef = useRef(0);
  useEffect(() => {
    if (!parsed || parsing || readTurnRef.current === turn) return;
    readTurnRef.current = turn;
    const reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    document.getElementById('scan-cards')?.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' });
    document.getElementById('scan-title')?.focus({ preventScroll: true });
  }, [parsed, parsing, turn]);

  // The back button (or the page's own way back) came to another entry of the history: its place is shown again. While
  // saving the list stays: the cards must not change under the posts.
  const [entry, setEntry] = useState(location.key);
  if (entry !== location.key) {
    setEntry(location.key);
    if (navigationType === 'POP' && !saving && !discarding.busy) {
      const step = stepOf(location.state);
      setPlace(step && step.paper === paper ? step.place : 'photo');
      setTurn(turn + 1);
    }
  }
  // The question "discard all?" belongs to the place it was asked in; while the list is being discarded it stays.
  const { busy: discardBusy, leave: leaveDiscard } = discarding;
  useEffect(() => { if (!discardBusy) leaveDiscard(); }, [location.key, discardBusy, leaveDiscard]);
  // The entry on top, and whether the page is still open, for code that runs after an await.
  const stepRef = useRef<Step | undefined>(undefined);
  const openRef = useRef(true);
  useEffect(() => {
    stepRef.current = stepOf(location.state);
  }, [location]);
  useEffect(() => {
    openRef.current = true;
    return () => { openRef.current = false; };
  }, []);
  /** Shows a place, with an entry of its own in the browser's history (or in the one of the place it replaces). */
  const go = (next: Place, { paper: of = paper, from = place, replace = false }: { paper?: string; from?: Place; replace?: boolean } = {}) => {
    if (!openRef.current) return;
    const depth = stepRef.current?.depth ?? 0;
    const step: Step = replace && stepRef.current ? { ...stepRef.current, place: next } : { paper: of, place: next, from, depth: depth + 1 };
    setPlace(next);
    discarding.leave();
    setTurn((count) => count + 1);
    if (next === 'list') setListed(true);
    navigate('/scan', { replace, state: { scan: step } });
  };

  /** Back to step 1's own entry, so its next "back" leaves the page. */
  const rewind = () => {
    if (stepRef.current && openRef.current) navigate(-stepRef.current.depth);
  };
  // An entry of an earlier paper (or of this page before it was loaded again) has nothing to show: the page goes back to
  // step 1's own entry, and shows nothing until it is there. Step 1 shown on the old entry invited a back press meanwhile,
  // which the browser added to this way back: one step too far, out of the app.
  const leftOver = (() => {
    const step = stepOf(location.state);
    return navigationType === 'POP' && step !== undefined && (!parsed || step.paper !== paper) ? step : undefined;
  })();
  useEffect(() => {
    if (leftOver) navigate(-leftOver.depth);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.key]);

  // A camera never stays on after its picture was taken, replaced or left.
  useEffect(() => () => stream?.getTracks().forEach((track) => track.stop()), [stream]);

  /** The phone may ask first whether the camera is allowed. Nobody waits for it any more: the page was left, or a photo
   *  or a paper is open. */
  const tooLateRef = useRef(false);
  useEffect(() => {
    tooLateRef.current = capturedImage !== null || parsed !== null;
    return () => { tooLateRef.current = true; };
  }, [capturedImage, parsed]);

  const startCamera = async (mode: 'environment' | 'user' = facingMode) => {
    if (stream) {
      stream.getTracks().forEach((t) => t.stop());
      setStream(null);
    }
    setOpening(true);
    try {
      // Ask for more than the usual 640x480 default: small print on a medicine bag needs the pixels.
      const s = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: mode, width: { ideal: 1920 }, height: { ideal: 1080 } },
      });
      if (tooLateRef.current) {
        s.getTracks().forEach((track) => track.stop());
        return;
      }
      setStream(s);
      setCameraError(false);
    } catch {
      setCameraError(true);
    } finally {
      setOpening(false);
    }
  };

  const switchCamera = async () => {
    const next = facingMode === 'environment' ? 'user' : 'environment';
    setFacingMode(next);
    await startCamera(next);
  };

  const capture = () => {
    if (!videoRef.current) return;
    const canvas = document.createElement('canvas');
    canvas.width = videoRef.current.videoWidth;
    canvas.height = videoRef.current.videoHeight;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.drawImage(videoRef.current, 0, 0);
    setCapturedImage(canvas.toDataURL('image/jpeg'));
    stream?.getTracks().forEach((t) => t.stop());
    setStream(null);
  };

  /** A picture already taken, from the phone's photos: from here on the same as one from the camera. */
  const choosePhoto = async (file: File) => {
    setParseError('');
    setCameraError(false);
    try {
      setCapturedImage(await picture(file));
    } catch {
      setParseError(t('scan.errors.invalid_image'));
    }
  };

  const retake = () => {
    setCapturedImage(null);
    setParsed(null);
    setDrafts([]);
    setParseError('');
    setLineOpenId(null);
    setPlace('photo');
    rewind();
    startCamera();
  };

  const dataUrlToFile = (dataUrl: string, filename: string): File => {
    const arr = dataUrl.split(',');
    const mime = arr[0].match(/:(.*?);/)?.[1] || 'image/jpeg';
    const bstr = atob(arr[1]);
    let n = bstr.length;
    const u8arr = new Uint8Array(n);
    while (n--) u8arr[n] = bstr.charCodeAt(n);
    return new File([u8arr], filename, { type: mime });
  };

  /**
   * The cards of a paper that just loaded (a scan or a LINE list): sorted with the list held, then again with the
   * list read now. A list that could not be read keeps the held one and the cards as they are; an answer for a paper
   * that is no longer on screen is dropped. `lineId` names the LINE list the paper is (its id as the server's answer
   * gives it): its lines get their tokens.
   */
  const showPaper = async (scan: ScanResult, today: string, lineId?: string) => {
    const load = ++loadRef.current;
    forgetRefills();
    const id = newId();
    setPaper(id);
    setListed(false);
    setChecked(new Map());
    setAnswers(new Map());
    go(0, { paper: id, from: 'photo' });
    if (lineId) {
      // The k-th line with the same fingerprint (k = 2, 3, ..., in the list's order) adds `#k`, so two lines read
      // the same never share a token; the first keeps `<id>:<fingerprint>`.
      const seen = new Map<string, number>();
      medicinesOf(scan).forEach((med) => {
        const token = `${lineId}:${lineFingerprint(med)}`;
        const k = (seen.get(token) ?? 0) + 1;
        seen.set(token, k);
        tokensRef.current.set(med, k === 1 ? token : `${token}#${k}`);
      });
    }
    // A bag that was sent before and has had no answer comes back as it was sent. One the patient stopped waiting for keeps
    // its token: by it the list, and for a renewal the server, know the bag.
    const read = medicinesOf(scan).map((med) => draftFrom(med, scan, today));
    const before = earlierSaves(read, tokenOf);
    const cards = read.map((card, index) => {
      const save = before[index];
      const shown = !save || save.aside ? card : unansweredCard(save);
      if (save) tokensRef.current.set(shown.source, save.values.token);
      return shown;
    });
    setDrafts(sorted(cards, medicinesRef.current, scan, today));
    const { list, added } = await readMedicines(getAuthHeaders());
    if (list === null || load !== loadRef.current) return;
    holdMedicines(list, added);
    setDrafts((current) => sorted(current, list, scan, today));
  };

  const parseImage = async () => {
    if (!capturedImage) return;
    setParsing(true);
    setParseError('');
    setParsed(null);
    setDrafts([]);
    setLineOpenId(null);

    try {
      const file = dataUrlToFile(capturedImage, 'prescription.jpg');
      const result = await aiApi.parsePrescription(file);

      if (result.error) {
        setPhotoProblem(PHOTO_PROBLEMS.includes(result.code ?? ''));
        // The server's text is English only; show the page's own words for every reason it gives.
        setParseError(result.code ? t(`scan.errors.${result.code}`, { defaultValue: result.error }) : result.error);
      } else {
        const scan = result as ScanResult;
        const today = isoDate(new Date());
        setParsed(scan);
        // Sorted with the patient's list: a medicine already in it is a renewal or the same bag.
        await showPaper(scan, today);
      }
    } catch (error) {
      setPhotoProblem(false);
      const timedOut = error instanceof Error && ['AbortError', 'TimeoutError'].includes(error.name);
      setParseError(t(timedOut ? 'scan.timeout' : 'scan.connectionFailed'));
    } finally {
      setParsing(false);
    }
  };

  /** Open a photo read from LINE: the same cards a fresh scan gives (no photo is shown; the server keeps none). */
  const openLineDraft = async (id: string) => {
    setLineError('');
    setOpeningLine(true);
    try {
      const answer = await fetchWithin(`/api/line-drafts/${id}`, { headers: getAuthHeaders() });
      if (answer.unknown) {
        setLineError(t('scan.connectionFailed'));   // it may well be there: only the answer did not come
        return;
      }
      if (!answer.ok) throw new Error(String(answer.status));
      const body = answer.body as { id?: unknown; expires_at?: unknown; result: unknown };
      const scan = body.result as ScanResult;
      const today = isoDate(new Date());
      // The current stream, not this closure's: the list can open from the mount effect, after a camera start.
      setStream((current) => {
        current?.getTracks().forEach((track) => track.stop());
        return null;
      });
      setCapturedImage(null);
      setParseError('');
      setAddError('');
      setParsed(scan);
      setLineOpenId(id);
      setLineExpiresAt(typeof body.expires_at === 'string' ? body.expires_at : undefined);
      discarding.leave();
      await showPaper(scan, today, typeof body.id === 'string' && body.id ? body.id : id);
    } catch (error) {
      console.warn('Opening a LINE photo failed', error);
      setLineError(t('scan.lineOpenFailed'));
      // It may have expired or been saved on another screen.
      setLineDrafts(await lineDraftRows(getAuthHeaders()));
    } finally {
      setOpeningLine(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    // The dashboard's pop-up and LINE's Change items button open /scan?line=<id>: that list opens by itself, once.
    const lineParam = searchParams.get('line');
    lineDraftRows(getAuthHeaders()).then((rows) => {
      if (cancelled) return;
      setLineDrafts(rows);
      if (lineParam) {
        setSearchParams({}, { replace: true });
        forgetWantedLineDraft();
        openLineDraft(lineParam);
      }
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** Discard all: ends this LINE list's session. Only its cards go; saved medicines are not touched. */
  const discardLineDraft = async () => {
    const id = discarding.about;
    if (!id) return;
    setAddError('');
    let over = false;
    const answer = await discarding.send(async () => {
      const res = await fetch(`/api/line-drafts/${id}/discard`, { method: 'POST', headers: getAuthHeaders() });
      // 404: the session is already over (saved or discarded on LINE, or timed out). Trying again cannot help.
      over = res.status === 404;
      if (!res.ok && !over) console.warn('Discarding the LINE list failed', res.status);
      return res.ok || over;
    }, true);
    if (answer === 'done') setLineDrafts((rows) => rows.filter((row) => row.id !== id));
    if (lineOpenRef.current !== id) return;   // a late answer: another list, or a photo, is open by now
    if (answer === 'failed') setAddError(t('scan.discardFailed'));
    if (answer !== 'done') return;
    setLineOpenId(null);
    setParsed(null);
    setDrafts([]);
    setPlace('photo');
    rewind();
    setAddError('');
    setLineError(over ? t('scan.lineOpenFailed') : '');
  };

  const addBlankDraft = () => {
    if (!parsed) return;
    const day = isoDate(new Date());
    // A copy: each added card has a medicine object of its own, so a token of its own.
    const blank = draftFrom({ ...BLANK_MEDICINE }, parsed, day);
    // The paper's use-before date can be past: the patient never entered it, so it must not block this card.
    const lastDay = blank.lastDay !== '' && blank.lastDay < day ? '' : blank.lastDay;
    setDrafts((current) => sortCards([...current, { ...blank, include: true, lastDay }]));
    setAddError('');
    go(drafts.length);
  };

  /** Tell the server this LINE list's session is over because its medicines are saved. */
  const finishLineDraft = async (id: string, headers: Record<string, string>) => {
    const { ok, status } = await fetchWithin(`/api/line-drafts/${id}/saved`, { method: 'POST', headers });
    if (!ok) {
      console.warn('Marking the LINE list saved failed', status);
      return;
    }
    setLineDrafts((rows) => rows.filter((row) => row.id !== id));
    setLineOpenId(null);
  };

  /** After a card is removed or unticked: when the list is done (listDone), the session is over too. */
  const finishIfAllSaved = (cards: MedicineDraft[]) => {
    if (!lineOpenId || saving) return;
    if (listDone(cards)) finishLineDraft(lineOpenId, getAuthHeaders());
  };

  /** Every card's kind and block, from its current values: called after every change to the cards. */
  const sortCards = (cards: MedicineDraft[]) =>
    (parsed ? sorted(cards, medicinesRef.current, parsed, isoDate(new Date())) : cards);

  /** A change the patient made to a card: the cards are sorted again, so the kind follows the card. */
  const updateDraft = (index: number, change: (draft: MedicineDraft) => MedicineDraft) => {
    setDrafts((current) => sortCards(current.map((draft, i) => (i === index ? change(draft) : draft))));
  };

  const isChecked = (draft: MedicineDraft) => checked.has(draft.source) && checked.get(draft.source) === draft.kind;

  /** Another medicine, or the list. The place the patient came from is one step back, not one more step forward. */
  const show = (next: Place) => {
    const step = stepRef.current;
    if (step && step.paper === paper && step.place === place && step.from === next) navigate(-1);
    else go(next);
  };

  /** After a decision: the next medicine nobody has looked at yet, and after the last one the list before saving. */
  const nextOf = (cards: MedicineDraft[], done?: ScannedMedicine): Place => {
    const next = cards.findIndex((draft) => draft.status !== 'saved' && draft.source !== done && !isChecked(draft));
    return next < 0 ? 'list' : next;
  };

  /** The patient looked at a medicine and decided: in or out (the tick), or only that it cannot be added. */
  const decide = (index: number, include?: boolean) => {
    const draft = drafts[index];
    setAddError('');
    if (include !== undefined && include !== draft.include) {
      updateDraft(index, (d) => ({ ...d, include }));
      if (!include) finishIfAllSaved(drafts.map((d, i) => (i === index ? { ...d, include } : d)));
    }
    setChecked((known) => new Map(known).set(draft.source, draft.kind));
    show(nextOf(drafts, draft.source));
  };

  /** What was typed on a medicine: it has to be looked at again, and the questions it answers are answered. */
  const changeDraft = (index: number, change: (draft: MedicineDraft) => MedicineDraft, ...answered: Question[]) => {
    const { source } = drafts[index];
    updateDraft(index, change);
    setChecked((known) => new Map([...known].filter(([medicine]) => medicine !== source)));
    if (answered.length > 0) answer(source, ...answered);
  };

  const answer = (about: ScannedMedicine, ...questions: Question[]) =>
    setAnswers((known) => new Map(known).set(about, new Set([...known.get(about) ?? [], ...questions])));

  const removeDraft = (index: number) => {
    const kept = sortCards(drafts.filter((_, i) => i !== index));
    setDrafts(kept);
    setAddError('');
    finishIfAllSaved(kept);
    go(nextOf(kept), { replace: true });
  };

  /**
   * The patient does not wait for the answer about a card any longer. The list says first whether it was stored after all;
   * if not, the card can be changed again. False when the list could not be read: then nothing changes.
   */
  const fillAgain = async (index: number) => {
    if (!parsed) return false;
    setSaving(true);
    loadRef.current++;
    const { list, added } = await readMedicines(getAuthHeaders());
    setSaving(false);
    if (list === null) return false;
    holdMedicines(list, added);
    let cards = savedByToken(drafts, list, (_, i) => i === index);
    const { source, status } = cards[index];
    if (status !== 'saved') {
      const save = lastSave(drafts[index]);
      if (save) setAside(save);
      requestIdsRef.current.delete(source);
      cards = cards.map((draft, i) => (i === index ? { ...draft, errorKey: 'scan.notInList' } : draft));
      setChecked((known) => new Map([...known].filter(([medicine]) => medicine !== source)));
    }
    setDrafts(sortCards(cards));
    finishIfAllSaved(cards);
    if (status === 'saved' && !listed) go(nextOf(cards), { replace: true });
    return true;
  };

  /** A card's save state while saving (no sort: nothing the rules read changes). `untick` clears its tick. */
  const setCardStatus = (index: number, status: MedicineDraft['status'], errorKey?: string, untick = false) => {
    setDrafts((current) => current.map((draft, i) => (
      i === index ? { ...draft, status, errorKey, include: untick ? false : draft.include } : draft)));
  };

  // Each medicine a renewal card would renew: its newest refill day. Asked again after the entry was dropped (a new
  // paper, a renewal posted to it); a failed read is not kept, so the next ask tries again.
  const renewalIds = [...new Set(drafts.flatMap((draft) => (draft.renewal ? [draft.renewal.medId] : [])))];
  const renewalIdsKey = renewalIds.join(',');
  useEffect(() => {
    const headers = getAuthHeaders();
    if (!headers.Authorization) return;
    for (const id of renewalIds) {
      if (refillAsksRef.current.has(id)) continue;
      const ask = Symbol(String(id));
      refillAsksRef.current.set(id, ask);
      lastRefillDay(id, headers).then((day) => {
        if (refillAsksRef.current.get(id) !== ask) return;
        if (day === null) refillAsksRef.current.delete(id);
        else setLastRefills((known) => ({ ...known, [id]: day }));
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [renewalIdsKey, lastRefills]);

  const today = isoDate(new Date());
  const selected = drafts.filter((draft) => draft.include && draft.status !== 'saved');
  const savedCount = drafts.filter((draft) => draft.status === 'saved').length;
  // A failed card (a renewal that was refused is unticked) keeps the save button and its note on screen.
  const allDone = (cards: MedicineDraft[]) => cards.some((d) => d.status === 'saved')
    && cards.every((d) => d.status === 'saved' || !d.include) && !cards.some((d) => d.status === 'failed');
  const allSaved = allDone(drafts);
  // Renewal cards still waiting for a tick: the green box says how many.
  const waitingCount = drafts.filter(waitsForTick).length;

  const addSelected = async () => {
    if (!parsed) return;
    const headers = getAuthHeaders();
    // Why nothing was saved is shown next to the button pressed (the page can be long; a message at the top was
    // out of sight and the button looked dead).
    if (!headers.Authorization) {
      setAddError(t('scan.notLoggedIn'));
      return;
    }
    if (selected.length === 0) {
      setAddError(t('scan.noneSelected'));
      return;
    }
    // Problems are shown on their cards; nothing is saved until every kept medicine can be.
    const showFirstProblem = (cards: MedicineDraft[]) => {
      const first = cards.findIndex((draft) => draft.include && draft.status !== 'saved' && !isUnanswered(draft) && cardProblem(draft, today));
      if (first < 0) return false;
      setAddError(t('scan.fixProblems'));
      document.getElementById(`scan-card-${first}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      return true;
    };
    if (showFirstProblem(drafts)) return;
    setAddError('');
    setParseError('');
    discarding.leave();
    setSaving(true);
    // A list read for the paper's load that comes back now would replace the one read for this save: it is dropped.
    loadRef.current++;
    // Sorted once more with a fresh list: a save whose answer was lost may have stored the medicine after all (the
    // card is then the same bag), and a medicine added meanwhile makes a card a renewal, unticked. No fresh list,
    // no save: a list that could not be read cannot tell a new medicine from one the patient already has.
    const read = await readMedicines(headers);
    const fresh = read.list;
    if (fresh === null) {
      setAddError(t(read.status === 401 ? 'scan.notLoggedIn'
        : read.status === 403 && read.detail === 'consent_required' ? 'scan.errors.consent_required'
          : 'scan.listUnread'));
      setSaving(false);
      return;
    }
    holdMedicines(fresh, read.added);
    // A card that failed earlier whose token is on its own medicine now was stored after all (its answer, and maybe
    // the list read after it, were lost): it is saved, before the guard below compares the cards.
    const known = savedByToken(drafts, fresh, (draft) => draft.status === 'failed');
    let current = sorted(known, fresh, parsed, today);
    // A tick is consent to what the card showed: a ticked card the rules unticked, one whose kind changed (a renewal
    // whose medicine left the list is no new medicine the patient chose), or a renewal whose figures moved, is
    // unticked and nothing is posted in this press, so the patient looks again first.
    const moved = current.map((draft, index) => {
      const before = known[index];
      if (!before.include || before.status === 'saved') return false;
      return !draft.include || draft.kind !== before.kind
        || (isRenewal(draft) && !sameRenewal(before.renewal, draft.renewal));
    });
    // One renewal per medicine in a press: each card's figures are counted from the list read before the posts, so a
    // later card for the same medicine waits until it shows the figures after the first.
    const renewing = new Set<number>();
    const twice = current.map((draft, index) => {
      if (moved[index] || !draft.include || draft.status === 'saved' || !isRenewal(draft) || !draft.renewal) return false;
      if (renewing.has(draft.renewal.medId)) return true;
      renewing.add(draft.renewal.medId);
      return false;
    });
    if (moved.some(Boolean) || twice.some(Boolean)) {
      current = current.map((draft, index) => (moved[index] || twice[index] ? { ...draft, include: false } : draft));
      setDrafts(current);
      const first = moved.some(Boolean) ? moved.indexOf(true) : twice.indexOf(true);
      setAddError(t(moved.some(Boolean) ? 'scan.listChanged' : 'scan.oneRenewalEach'));
      document.getElementById(`scan-card-${first}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      setSaving(false);
      return;
    }
    setDrafts(current);
    if (showFirstProblem(current)) {
      setSaving(false);
      return;
    }
    // The cards as the loop leaves them (a copy: the array above is now the page's state).
    current = [...current];
    const posted = new Set<number>();
    const renewed = new Set<number>();
    // No answer within the limit: the others would wait as long, so they are left for the next press.
    let silent = false;
    for (let index = 0; index < current.length && !silent; index++) {
      const draft = current[index];
      if (!draft.include || draft.status === 'saved') continue;
      // A ticked renewal renews its medicine; only a confirmed "check first" card also takes the card's way of taking.
      const renewal = isRenewal(draft) ? draft.renewal : null;
      if (isRenewal(draft) && !renewal) continue;   // which medicine it is for is not known: it cannot be ticked
      setCardStatus(index, 'saving');
      posted.add(index);
      if (renewal) renewed.add(renewal.medId);
      const token = tokenOf(draft);
      const save = (isUnanswered(draft) && lastSave(draft)) || saveOf({
        about: SCAN,
        url: renewal ? `/api/medications/${renewal.medId}/renew${draft.kind === 'renew_check' ? '?apply_way=true' : ''}` : '/api/medications',
        body: withToken(sentBody(draft, parsed), token),
        values: { draft, token, paper: paperOf(draft, parsed) },
        id: requestIdOf(draft),
      });
      keepSave(draft, save);
      const answer = await send(save);
      silent = answer.late;
      const detail = detailOf(answer.body);
      // The server's text can be an English database message; it goes to the console, the card says why in the page's
      // language.
      if (!answer.ok) console.warn('Saving a scanned medicine failed', answer.status, detail);
      // A refused renewal is never sent again by a second press: its tick is cleared. The same bag is a final answer
      // (the bag was already counted): settled, not failed.
      const next: MedicineDraft = answer.state === 'stored' ? { ...draft, status: 'saved', errorKey: undefined }
        : answer.state === 'unanswered' ? { ...draft, status: 'failed', errorKey: whyWaiting(answer.status) }
          : renewal && answer.status === 409 && detail === 'same_bag' ? { ...draft, status: 'idle', errorKey: 'scan.renewSameBag', include: false }
            : { ...draft, status: 'failed', errorKey: saveErrorKey(answer.status, detail), include: renewal ? false : draft.include };
      setCardStatus(index, next.status, next.errorKey, !next.include);
      current[index] = next;
    }
    // The list is read again so each card shows its medicine as it is now, and the refill day of every medicine a
    // renewal was posted to is asked again. A post that did not answer OK but whose token is on its own medicine now
    // was stored: that card is saved.
    const { list: after, added } = silent ? { list: null, added: {} } : await readMedicines(headers);
    if (after !== null) {
      holdMedicines(after, added);
      // The token comes first, also for a 409 same_bag: a card whose token is on its own medicine stored it. Every
      // failed card is checked, also one that failed in an earlier press.
      current = savedByToken(current, after, (draft, index) => draft.status === 'failed' || posted.has(index));
      current = sorted(current, after, parsed, today);
    }
    setDrafts(current);
    if (renewed.size > 0) forgetRefills([...renewed]);
    const failed = current.filter((draft) => draft.status === 'failed');
    if (failed.length > 0) {
      setAddError(failed.every(isUnanswered) ? t(failed[failed.length - 1].errorKey!, { button: t('common.save') }) : t('scan.someFailed'));
      document.getElementById(`scan-card-${current.indexOf(failed[0])}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    // A LINE list is marked saved only when it is done; a failed card or a renewal left keeps it.
    if (lineOpenId && listDone(current)) await finishLineDraft(lineOpenId, headers);
    // New medicines change which doses the server refuses.
    forgetRefusals();
    setSaving(false);
    // What came of it stands above the list, where the button was below it.
    if (allDone(current)) setTurn((count) => count + 1);
  };

  const lineLeft = timeLeft(lineExpiresAt, now);
  const start = parsed ? courseStart(parsed, today) : today;
  // A note printed once for the whole paper (◎請按時服藥) is shown once, above the cards, not on every card.
  const warnings = drafts.map((draft) => na(draft.source.warning));
  const sharedWarning = drafts.length > 1 && warnings[0] && warnings.every((w) => w === warnings[0])
    ? warnings[0]
    : undefined;

  const details: [string, string | undefined][] = parsed
    ? [
        [t('scan.hospital'), na(parsed.hospital)],
        [t('scan.pharmacy'), na(parsed.pharmacy)],
        [t('scan.prescriptionNo'), na(parsed.prescription_no)],
        [t('scan.patient'), na(parsed.patient_name)],
        [t('scan.physician'), na(parsed.physician)],
        [t('scan.pharmacist'), na(parsed.pharmacist)],
        [t('scan.visitDate'), na(parsed.visit_date)],
        [t('scan.dateDispensed'), na(parsed.date_dispensed)],
        [t('scan.useBefore'), na(parsed.use_before)],
      ]
    : [];
  const shownDetails = details.filter((detail): detail is [string, string] => !!detail[1]);

  /** Save, once every medicine that would be saved was looked at as it is now. */
  const save = () => {
    const unseen = drafts.findIndex((draft) => draft.include && draft.status !== 'saved' && !isChecked(draft));
    if (unseen < 0) {
      addSelected();
      return;
    }
    setAddError(t('scan.notChecked'));
    document.getElementById(`scan-card-${unseen}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  };

  // The list can be shorter than when the step was taken (a medicine was removed).
  const index = typeof place === 'number' ? Math.min(place, drafts.length - 1) : -1;
  const card = index < 0 ? undefined : drafts[index];
  // Only a medicine with dose times reminds; what is said about reminders counts them.
  const toRemind = allSaved ? drafts.filter((draft) => draft.status === 'saved') : selected;
  const reminding = toRemind.filter((draft) => hasDoseTimes(draft, medicines)).length;
  const step: ScanStep = !parsed || parsing || place === 'photo' ? 'photo' : card ? 'check' : 'save';
  const openRow = lineDrafts.find((row) => row.id === lineOpenId);
  const waiting = lineDrafts.filter((row) => row !== openRow);
  const lineLists = <LineLists rows={waiting} disabled={saving || discarding.busy || openingLine} onOpen={openLineDraft} />;
  // Outside the rows: the list that failed to open is often the only one, so no row is left to show it in.
  const lineNotice = lineError && <Notice role="alert" icon="error" tone="error">{lineError}</Notice>;
  const discard = lineOpenId && !allSaved && (
    <DiscardList question={discarding} disabled={saving} error={step === 'check' ? addError : undefined}
      onAsk={() => discarding.ask(lineOpenId)} onDiscard={() => void discardLineDraft()} />
  );
  // The lists of LINE stand on this page now: before a photo is taken, and when this one is done.
  const lineShown = waiting.length > 0 && (step === 'photo' ? !stream && (!capturedImage || !!parsed) && !parsing : allSaved && !card);

  // What is printed once for the whole paper: a note, and a use-before date that is near or past.
  const expiry = parsed ? getExpiryStatus(parsed.use_before) : null;
  const paperNote = expiry?.status === 'expired' ? t('medications.expiredOn', { date: expiry.iso })
    : expiry?.status === 'soon' ? (expiry.daysLeft === 0 ? t('medications.expiresToday', { date: expiry.iso })
      : t('medications.expiresInDays', { days: expiry.daysLeft, date: expiry.iso }))
      : undefined;

  const pageTitle = (
    <PageTitle badge={lineShown && <Badge tone="info" icon="mark_chat_unread">{t('scan.lineWaiting', { count: waiting.length })}</Badge>}>
      {t('scan.title')}
    </PageTitle>
  );

  if (leftOver) return <Loading />;

  if (step === 'photo') {
    // On Kebbi's low screen the picture and its buttons stand beside each other
    const beside = (stream || capturedImage) && !(parsed && !parsing);
    return (
      <div className={`mx-auto flex max-w-2xl flex-col gap-section ${beside ? 'low:max-w-4xl' : ''}`}>
        <div id="scan-cards" className="flex flex-col gap-gutter-md">
          <div id="scan-title" tabIndex={-1} className="outline-none">{pageTitle}</div>
          <ScanSteps step="photo" />
        </div>
        {lineNotice}
        {openingLine ? <Loading /> : parsed && !parsing ? (
          // Came back here with the back button: the answers are kept, and the way to them comes first.
          <>
            <Card soft raised className="text-center">
              {capturedImage && <BagPhoto src={capturedImage} className="max-h-[42vh]" />}
              <div>
                <p className="font-headline text-headline-md text-on-surface">{t('scan.foundMedicines', { count: drafts.length })}</p>
                <p className="font-body text-body-md text-on-surface-variant">{t('scan.resumeHelp')}</p>
              </div>
              <Button look="filled" onClick={() => go(nextOf(drafts))} className="w-full">{t('scan.resume')}</Button>
              <Button icon="photo_camera" onClick={retake} className="min-h-[56px] w-full">{t('scan.startOver')}</Button>
            </Card>
            {lineLists}
          </>
        ) : (
          <>
            {!stream && !capturedImage && lineLists}
            <PhotoStep videoRef={videoRef} stream={stream} photo={capturedImage} parsing={parsing} error={parseError}
              retakeFirst={photoProblem} cameraError={cameraError}
              onStart={() => startCamera()} onSwitch={switchCamera} onCapture={capture} onCancel={() => setStream(null)}
              onChoose={choosePhoto} onRetake={retake} onRead={parseImage} />
          </>
        )}
      </div>
    );
  }

  const title = card
    ? t(drafts.length === 1 ? 'scan.positionOnly' : 'scan.position', { n: index + 1, count: drafts.length })
    : t(allSaved ? 'scan.savedTitle' : !saving && drafts.some((d) => d.status === 'failed')
      ? (drafts.every((d) => d.status !== 'failed' || isUnanswered(d)) ? 'scan.state.unanswered' : 'scan.failedTitle')
      : selected.length > 0 || saving ? 'scan.saveTitle' : 'scan.nothingTitle');

  return (
    <div className={`mx-auto flex max-w-2xl flex-col gap-gutter-md ${card && capturedImage ? 'lg:max-w-none' : ''}`}>
      {pageTitle}
      <div id="scan-cards" className="flex flex-col gap-gutter-lg">
        <ScanSteps step={step} finished={allSaved && !card} />
        <h2 id="scan-title" tabIndex={-1} className="font-headline text-headline-md text-on-surface outline-none">{title}</h2>
      </div>
      <div className="-mt-gutter-sm flex flex-col gap-gutter-xs font-body text-body-md text-on-surface-variant empty:hidden">
        {card && index === 0 && !listed && (
          <>
            <p>{t('scan.foundMedicines', { count: drafts.length })}</p>
            <p>{t('scan.checkAgainstPaper')}</p>
          </>
        )}
        {!card && !allSaved && <p>{t('scan.saveHelp')}</p>}
        {openRow && <Fact icon="chat">{t('scan.fromLine', { count: openRow.count, time: clockTime(openRow.created_at) })}</Fact>}
        {lineOpenId && lineLeft && <Fact icon="schedule">{t('scan.lineTimeLeft', lineLeft)}</Fact>}
      </div>
      {paperNote && (!card || index === 0) && <Notice icon="warning" tone="look"><span className="text-on-surface">{paperNote}</span></Notice>}
      {sharedWarning && (!card || index === 0) && <Notice icon="description" title={t('scan.paperNote')}>{sharedWarning}</Notice>}

      {card ? (
        <div className={capturedImage ? 'items-start gap-gutter-xl lg:grid lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]' : ''}>
          {capturedImage && <div className="sticky top-[calc(var(--topbar,0px)+16px)] hidden lg:block"><BagPhoto src={capturedImage} className="max-h-[75vh]" /></div>}
          <div className="flex flex-col gap-gutter-md">
            <MedicineCheck key={cardKey(card)} draft={card} index={index} result={parsed as ScanResult} today={today} start={start}
              medicines={medicines} refill={card.renewal ? lastRefills[card.renewal.medId] : undefined}
              added={card.renewal ? addedDays[card.renewal.medId] : undefined} paperWarning={sharedWarning}
              answered={answers.get(card.source) ?? NO_ANSWERS}
              seen={isChecked(card)} last={drafts.every((d) => d === card || d.status === 'saved' || isChecked(d))}
              onChange={(change, ...answered) => changeDraft(index, change, ...answered)}
              onAnswer={(question) => answer(card.source, question)}
              onDecide={(include) => decide(index, include)} onNext={() => decide(index)} onFillAgain={() => fillAgain(index)} />

            <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,9rem),1fr))] gap-gutter-sm empty:hidden">
              {index > 0 && <Button icon="chevron_left" onClick={() => show(index - 1)} disabled={saving}>{t('scan.previous')}</Button>}
              {listed && <Button icon="checklist" onClick={() => show('list')} disabled={saving}>{t('scan.backToList')}</Button>}
            </div>

            {capturedImage && (
              <div className="lg:hidden">
                <FoldCard icon="image" title={t('scan.myPhoto')}><BagPhoto src={capturedImage} /></FoldCard>
              </div>
            )}
            <FoldCard key={`more-${cardKey(card)}`} icon="edit_note" title={t('scan.moreOptions')}>
              <div className="flex flex-col gap-gutter-sm">
                {lineOpenId && card.status !== 'saved' && !isUnanswered(card) && (
                  <Button look="leave" icon="delete" onClick={() => removeDraft(index)} disabled={saving || discarding.busy} className="w-full">
                    {t('scan.removeMedicine', { n: index + 1 })}
                  </Button>
                )}
                <Button icon="photo_camera" onClick={retake} disabled={saving} className="w-full">{t('scan.startOver')}</Button>
                {discard}
              </div>
            </FoldCard>
          </div>
        </div>
      ) : (
        <SaveStep drafts={drafts} sentOf={(draft) => sentBody(draft, parsed as ScanResult)} today={today}
          selected={selected.length} savedCount={savedCount} waitingCount={waitingCount}
          reminders={reminding === toRemind.length ? 'all' : reminding > 0 ? 'some' : 'none'}
          allSaved={allSaved} saving={saving} discarding={discarding.busy} error={addError} details={shownDetails} isSeen={isChecked}
          onOpen={show} onSave={save} onAdd={lineOpenId ? addBlankDraft : undefined} onScanAnother={retake}
          lineLists={allSaved && <>{lineNotice}{lineLists}</>} discard={discard} />
      )}
    </div>
  );
}
