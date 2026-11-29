import { useState, useRef, useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { getFaceToken } from '../lib/face-auth';
import { useNow } from '../hooks/useNow';
import { aiApi } from '../lib/ai-api';
import { getExpiryStatus } from '../lib/expiry';
import { forgetRefusals } from '../lib/doses';
import {
  DOSE_FORMS, SLOTS, TIME_SLOTS, activeMedicineOf, autoRecordable, cardProblem, courseStart, doseLimits, draftFrom,
  isoDate, medicationPayload, medicinesOf, na, renewalPayload, saveErrorKey, sameName, sameStrength, sortDrafts,
  timesPerDayOf,
  withAsNeeded, withDays, withSlot, withTimesPerDay, withoutCustomTime,
} from '../lib/scan';
import type { ActiveMedicine, DoseForm, MedicineDraft, ScanResult, ScannedMedicine, Slot } from '../lib/scan';
import { forgetWantedLineDraft, lineDraftRows, timeLeft, type LineDraftRow } from '../lib/line-drafts';
import {
  Camera,
  RotateCcw,
  Check,
  Scan as ScanIcon,
  Loader2,
  Pill,
  AlertTriangle,
  SwitchCamera,
  Clock,
  Building2,
  X,
  Zap,
  Info,
  Plus,
  Trash2,
} from 'lucide-react';

const INPUT = 'w-full px-3 py-2.5 rounded-xl bg-gray-50 border border-gray-200 text-gray-900 text-base focus:outline-none focus:ring-2 focus:ring-[#0057B8]/30 focus:border-[#0057B8] transition-all disabled:opacity-60';
const LABEL = 'block text-sm text-gray-500 mb-1';

function getAuthHeaders(): Record<string, string> {
  const token = getFaceToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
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
  try {
    const res = await fetch('/api/medications', { headers });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      return { list: null, added: {}, status: res.status, detail: body?.detail };
    }
    const rows: unknown = await res.json();
    if (!Array.isArray(rows)) return { list: null, added: {}, status: res.status };
    const active = rows.filter((med) => med && typeof med === 'object' && med.is_active !== false
      && typeof med.id === 'number' && typeof med.name === 'string');
    const added: Record<number, string> = {};
    for (const med of active) {
      const when = new Date(String(med.created_at));
      if (med.created_at && !Number.isNaN(when.getTime())) added[med.id] = isoDate(when);
    }
    return { list: active.map(activeMedicineOf), added, status: res.status };
  } catch {
    return { list: null, added: {}, status: null };
  }
}

/** A card's token: random, made once per card when its paper loads; the server keeps it with what the card stored. */
function newToken(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  // Outside a secure context (plain http on the home network) randomUUID is missing; the same form from random bytes.
  const hex = Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) => byte.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-4${hex.slice(13, 16)}-${hex.slice(16, 20)}-${hex.slice(20, 32)}`;
}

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

/** A renewal card answered 409 same_bag: settled (the bag was counted before), never failed. */
const isSettled = (draft: MedicineDraft) => draft.status === 'idle' && draft.errorKey === 'scan.renewSameBag';

/**
 * The day of a medicine's newest refill (GET /api/medications/{id}/supply, newest first): '' when it has none, null
 * when it could not be read.
 */
async function lastRefillDay(id: number, headers: Record<string, string>): Promise<string | null> {
  try {
    const res = await fetch(`/api/medications/${id}/supply`, { headers });
    if (!res.ok) return null;
    const rows: unknown = await res.json();
    if (!Array.isArray(rows)) return null;
    const first: unknown = rows[0];
    if (!first || typeof first !== 'object') return '';
    const when = new Date(String((first as { created_at?: unknown }).created_at));
    return Number.isNaN(when.getTime()) ? '' : isoDate(when);
  } catch {
    return null;
  }
}

const isRenewal = (draft: MedicineDraft) => draft.kind === 'renew' || draft.kind === 'renew_check';

/** A renewal card the patient could still tick (or pick, then tick): it waits for them. */
const waitsForTick = (draft: MedicineDraft) =>
  isRenewal(draft) && !draft.block && draft.status !== 'saved' && !isSettled(draft);

/**
 * Whether a LINE list is done: something saved or settled as the same bag, no card failed, no unsaved card ticked,
 * and no renewal left waiting for a tick.
 */
const listDone = (cards: MedicineDraft[]) => cards.some((d) => d.status === 'saved' || isSettled(d))
  && !cards.some((d) => d.status === 'failed')
  && !cards.some((d) => d.include && d.status !== 'saved')
  && !cards.some(waitsForTick);

/** Whether a renewal would now change other figures than the ones the patient saw when ticking. */
const sameRenewal = (before: MedicineDraft['renewal'], after: MedicineDraft['renewal']) =>
  before?.medId === after?.medId && before?.addPills === after?.addPills && before?.oldPills === after?.oldPills
  && before?.oldLastDay === after?.oldLastDay && before?.newLastDay === after?.newLastDay;

/** A medicine taken only on some days of the week (the rules' test in sameWay). */
const someWeekdays = (medicine: ActiveMedicine) => {
  const days = medicine.schedule_time?.weekdays;
  return Array.isArray(days) && ![1, 2, 3, 4, 5, 6, 7].every((day) => days.includes(day));
};

/** An empty medicine for "Add a medicine" on a LINE list: the patient types what the photo missed. */
const BLANK_MEDICINE: ScannedMedicine = {
  med_name: '', dosage: '', quantity: '', pill_count: null, instructions: '', amount_each_intake: '',
  schedule_time: {}, schedule_source: 'none', stock: null, total_intake: '', intake_time_label: '', warning: '',
  pill_description: '', clinical_uses: '', manufacturer: '',
};

/** The clock time of each preset dose time (the server's schedule.PRESET_TIMES). */
const PRESET_TIMES: Record<(typeof TIME_SLOTS)[number], string> = {
  morning: '08:00', noon: '12:00', night: '20:00', bedtime: '22:00',
};

function clockTime(iso: string): string {
  const d = new Date(iso);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

export default function Scan() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const now = useNow();
  const videoRef = useRef<HTMLVideoElement>(null);
  const [stream, setStream] = useState<MediaStream | null>(null);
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
  // Each card as it was last sent by a post that may have stored it (an OK answer, or none, or a 5xx); a post the
  // server refused stored nothing and leaves the earlier one. A card found stored by its token shows this.
  const postedRef = useRef(new WeakMap<ScannedMedicine, MedicineDraft>());
  const tokenOf = (draft: MedicineDraft) => {
    let token = tokensRef.current.get(draft.source);
    if (!token) {
      token = newToken();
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
  /** The body a card's post sends, without its token. */
  const bodyOf = (draft: MedicineDraft, result: ScanResult) => (isRenewal(draft) && draft.renewal
    ? renewalPayload(draft, result) : medicationPayload(draft, result));
  /**
   * The cards with every one `check` names whose token is on its own medicine set to saved: its post stored. The
   * card goes back to what that post sent, so the screen shows what is stored; when it was changed since, it says
   * so (scan.savedAsSent).
   */
  const savedByToken = (
    cards: MedicineDraft[], list: ActiveMedicine[], result: ScanResult,
    check: (draft: MedicineDraft, index: number) => boolean,
  ) => cards.map((draft, index) => {
    if (draft.status === 'saved' || !check(draft, index)) return draft;
    const sent = postedRef.current.get(draft.source) ?? draft;
    if (!storedByToken(sent, list)) return draft;
    const changed = JSON.stringify(bodyOf(sent, result)) !== JSON.stringify(bodyOf(draft, result));
    return { ...sent, status: 'saved' as const, include: true, errorKey: changed ? 'scan.savedAsSent' : undefined };
  });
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
  const [addError, setAddError] = useState('');
  const [saving, setSaving] = useState(false);
  const [flashOn, setFlashOn] = useState(false);
  const [lineDrafts, setLineDrafts] = useState<LineDraftRow[]>([]);
  const [lineOpenId, setLineOpenId] = useState<string | null>(null);
  const [lineError, setLineError] = useState('');
  const [lineExpiresAt, setLineExpiresAt] = useState<string | undefined>();
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [discarding, setDiscarding] = useState(false);
  const [searchParams, setSearchParams] = useSearchParams();
  // Set by Open on a LINE row: the cards render below the camera box, out of sight on a phone, so they are scrolled to.
  const scrollToCardsRef = useRef(false);

  useEffect(() => {
    if (!scrollToCardsRef.current || !parsed) return;
    scrollToCardsRef.current = false;
    const reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    document.getElementById('scan-cards')?.scrollIntoView({ behavior: reduceMotion ? 'auto' : 'smooth', block: 'start' });
  }, [parsed]);

  const startCamera = async (mode: 'environment' | 'user' = facingMode) => {
    if (stream) {
      stream.getTracks().forEach((t) => t.stop());
      setStream(null);
    }
    try {
      // Ask for more than the usual 640x480 default: small print on a medicine bag needs the pixels.
      const s = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: mode, width: { ideal: 1920 }, height: { ideal: 1080 } },
      });
      setStream(s);
      if (videoRef.current) videoRef.current.srcObject = s;
    } catch {
      alert(t('scan.cameraUnavailable'));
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

  const retake = () => {
    setCapturedImage(null);
    setParsed(null);
    setDrafts([]);
    setParseError('');
    setLineOpenId(null);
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
    setDrafts(sortDrafts(medicinesOf(scan).map((med) => draftFrom(med, scan, today)), medicinesRef.current, scan, today));
    const { list, added } = await readMedicines(getAuthHeaders());
    if (list === null || load !== loadRef.current) return;
    holdMedicines(list, added);
    setDrafts((current) => sortDrafts(current, list, scan, today));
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
      const timedOut = error instanceof Error && ['AbortError', 'TimeoutError'].includes(error.name);
      setParseError(t(timedOut ? 'scan.timeout' : 'scan.connectionFailed'));
    } finally {
      setParsing(false);
    }
  };

  /** Open a photo read from LINE: the same cards a fresh scan gives (no photo is shown; the server keeps none). */
  const openLineDraft = async (id: string) => {
    setLineError('');
    try {
      const res = await fetch(`/api/line-drafts/${id}`, { headers: getAuthHeaders() });
      if (!res.ok) throw new Error(String(res.status));
      const body = await res.json();
      const scan = body.result as ScanResult;
      const today = isoDate(new Date());
      // The current stream, not this closure's: the list can open from the mount effect, after a camera start.
      setStream((current) => {
        current?.getTracks().forEach((track) => track.stop());
        return null;
      });
      if (videoRef.current) videoRef.current.srcObject = null;
      setCapturedImage(null);
      setParseError('');
      setAddError('');
      scrollToCardsRef.current = true;
      setParsed(scan);
      setLineOpenId(id);
      setLineExpiresAt(typeof body.expires_at === 'string' ? body.expires_at : undefined);
      setConfirmDiscard(false);
      await showPaper(scan, today, typeof body.id === 'string' && body.id ? body.id : id);
    } catch (error) {
      console.warn('Opening a LINE photo failed', error);
      setLineError(t('scan.lineOpenFailed'));
      // It may have expired or been saved on another screen.
      setLineDrafts(await lineDraftRows(getAuthHeaders()));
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
    if (!lineOpenId) return;
    setDiscarding(true);
    setAddError('');
    try {
      const res = await fetch(`/api/line-drafts/${lineOpenId}/discard`, { method: 'POST', headers: getAuthHeaders() });
      // 404: the session is already over (saved or discarded on LINE, or timed out). Trying again cannot help.
      const over = res.status === 404;
      if (!res.ok && !over) throw new Error(String(res.status));
      setLineDrafts((rows) => rows.filter((row) => row.id !== lineOpenId));
      setLineOpenId(null);
      setParsed(null);
      setDrafts([]);
      setLineError(over ? t('scan.lineOpenFailed') : '');
    } catch (error) {
      console.warn('Discarding the LINE list failed', error);
      setAddError(t('scan.discardFailed'));
    } finally {
      setDiscarding(false);
      setConfirmDiscard(false);
    }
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
  };

  /** Tell the server this LINE list's session is over because its medicines are saved. */
  const finishLineDraft = async (id: string, headers: Record<string, string>) => {
    try {
      const res = await fetch(`/api/line-drafts/${id}/saved`, { method: 'POST', headers });
      if (res.ok) {
        setLineDrafts((rows) => rows.filter((row) => row.id !== id));
        setLineOpenId(null);
      } else {
        console.warn('Marking the LINE list saved failed', res.status);
      }
    } catch (error) {
      console.warn('Marking the LINE list saved failed', error);
    }
  };

  /** After a card is removed or unticked: when the list is done (listDone), the session is over too. */
  const finishIfAllSaved = (cards: MedicineDraft[]) => {
    if (!lineOpenId || saving) return;
    if (listDone(cards)) finishLineDraft(lineOpenId, getAuthHeaders());
  };

  /** Every card's kind and block, from its current values: called after every change to the cards. */
  const sortCards = (cards: MedicineDraft[]) =>
    (parsed ? sortDrafts(cards, medicinesRef.current, parsed, isoDate(new Date())) : cards);

  /** A change the patient made to a card: the cards are sorted again, so the kind follows the card. */
  const updateDraft = (index: number, change: (draft: MedicineDraft) => MedicineDraft) => {
    setDrafts((current) => sortCards(current.map((draft, i) => (i === index ? change(draft) : draft))));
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
  // A failed card (a renewal whose answer did not come is unticked) keeps the save button and its note on screen.
  const allSaved = drafts.length > 0 && savedCount > 0 && drafts.every((d) => d.status === 'saved' || !d.include)
    && !drafts.some((d) => d.status === 'failed');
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
      const first = cards.findIndex((draft) => draft.include && draft.status !== 'saved' && cardProblem(draft, today));
      if (first < 0) return false;
      setAddError(t('scan.fixProblems'));
      document.getElementById(`scan-card-${first}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      return true;
    };
    if (showFirstProblem(drafts)) return;
    setAddError('');
    setParseError('');
    setConfirmDiscard(false);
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
    const known = savedByToken(drafts, fresh, parsed, (draft) => draft.status === 'failed');
    let current = sortDrafts(known, fresh, parsed, today);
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
    // What each card posted in this press heard back, when it was not OK: `unknown` when the answer says nothing
    // about whether it stored (no answer, a 5xx).
    const outcomes = new Map<number, { medId: number | null; sameBag: boolean; unknown: boolean; errorKey: string }>();
    const renewed = new Set<number>();
    for (let index = 0; index < current.length; index++) {
      const draft = current[index];
      if (!draft.include || draft.status === 'saved') continue;
      setCardStatus(index, 'saving');
      // A ticked renewal renews its medicine; only a confirmed "check first" card also takes the card's way of taking.
      const renewal = isRenewal(draft) ? draft.renewal : null;
      if (renewal) renewed.add(renewal.medId);
      let outcome: { sameBag: boolean; unknown: boolean; errorKey: string } | null = null;
      try {
        if (isRenewal(draft) && !renewal) throw new Error('renewal without a medicine');
        const body = renewal ? renewalPayload(draft, parsed) : medicationPayload(draft, parsed);
        const res = await fetch(
          renewal
            ? `/api/medications/${renewal.medId}/renew${draft.kind === 'renew_check' ? '?apply_way=true' : ''}`
            : '/api/medications',
          {
            method: 'POST',
            headers: { ...headers, 'Content-Type': 'application/json' },
            body: JSON.stringify(withToken(body, tokenOf(draft))),
          },
        );
        if (!res.ok) {
          const err = await res.json().catch(() => ({}));
          // The server's text can be an English database message; it goes to the console, the card says why in
          // the page's language.
          console.warn('Saving a scanned medicine failed', res.status, err?.detail);
          const sameBag = !!renewal && res.status === 409 && err?.detail === 'same_bag';
          outcome = { sameBag, unknown: res.status >= 500, errorKey: sameBag ? 'scan.renewSameBag' : saveErrorKey(res.status, err?.detail) };
        }
      } catch (error) {
        console.warn('Saving a scanned medicine failed', error);
        outcome = { sameBag: false, unknown: true, errorKey: saveErrorKey(null, undefined) };
      }
      // A renewal that did not answer OK is never sent again by a second press: its tick is cleared. The same bag is a
      // final answer (the bag was already counted): settled, not failed.
      const next: MedicineDraft = !outcome ? { ...draft, status: 'saved', errorKey: undefined }
        : outcome.sameBag ? { ...draft, status: 'idle', errorKey: outcome.errorKey, include: false }
          : { ...draft, status: 'failed', errorKey: outcome.errorKey, include: renewal ? false : draft.include };
      if (outcome) outcomes.set(index, { ...outcome, medId: renewal ? renewal.medId : null });
      // What this post sent, when it may have stored it (a refusal stored nothing: the earlier one stays).
      if (!outcome || outcome.unknown) postedRef.current.set(draft.source, draft);
      setCardStatus(index, next.status, next.errorKey, !next.include);
      current[index] = next;
    }
    // The list is read again so each card shows its medicine as it is now, and the refill day of every medicine a
    // renewal was posted to is asked again. A post that did not answer OK but whose token is on its own medicine now
    // was stored: that card is saved. Only when this list cannot be read does a renewal with no answer say that it may
    // have been stored (scan.renewUnknown).
    const afterRead = await readMedicines(headers);
    const after = afterRead.list;
    if (after !== null) {
      holdMedicines(after, afterRead.added);
      // The token comes first, also for a 409 same_bag: a card whose token is on its own medicine stored it. Every
      // failed card is checked, also one that failed in an earlier press.
      current = savedByToken(current, after, parsed, (draft, index) => draft.status === 'failed' || outcomes.has(index));
      current = sortDrafts(current, after, parsed, today);
    } else {
      current = current.map((draft, index) => {
        const outcome = outcomes.get(index);
        return outcome && !outcome.sameBag && outcome.unknown && outcome.medId !== null
          ? { ...draft, errorKey: 'scan.renewUnknown' } : draft;
      });
    }
    setDrafts(current);
    if (renewed.size > 0) forgetRefills([...renewed]);
    const firstFailed = current.findIndex((draft) => draft.status === 'failed');
    if (firstFailed >= 0) {
      setAddError(t('scan.someFailed'));
      document.getElementById(`scan-card-${firstFailed}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
    // A LINE list is marked saved only when it is done; a failed card or a renewal left keeps it.
    if (lineOpenId && listDone(current)) await finishLineDraft(lineOpenId, headers);
    // New medicines change which doses the server refuses.
    forgetRefusals();
    setSaving(false);
  };

  const lineLeft = timeLeft(lineExpiresAt, now);
  const start = parsed ? courseStart(parsed, today) : today;
  // A note printed once for the whole paper (◎請按時服藥) is shown once, above the cards, not on every card.
  const warnings = drafts.map((draft) => na(draft.source.warning));
  const sharedWarning = drafts.length > 1 && warnings[0] && warnings.every((w) => w === warnings[0])
    ? warnings[0]
    : undefined;

  const problemText = (draft: MedicineDraft) => {
    const problem = cardProblem(draft, today);
    return problem ? t(`scan.problems.${problem}`) : null;
  };

  /** When a medicine is taken, in words: "as needed" when it is, then its dose times and meal marks as the card's
   * boxes name them. */
  const whenText = (asNeeded: boolean, slots: Partial<Record<Slot, boolean>>, customTimes: string[]) => [
    ...(asNeeded ? [t('medications.asNeeded')] : []),
    ...SLOTS.filter((slot) => slots[slot] === true).map((slot) => t(`scan.slots.${slot}`)),
    ...[...customTimes].sort(),
  ].join(' · ') || '—';

  /**
   * For a "check first" card: each value the confirmed renewal (apply_way) really replaces, old and new, where they
   * differ. As the server does: an empty strength on the card keeps the medicine's, and a card with no dose time
   * keeps its dose times and meal marks; the dose form, the amount each time and the as-needed mark are always the
   * card's. The days of the week are always kept.
   */
  const renewalChanges = (draft: MedicineDraft): string[] => {
    const medicine = draft.kind === 'renew_check' ? medicines.find((med) => med.id === draft.renewal?.medId) : undefined;
    if (!medicine) return [];
    const change = (label: string, old: string, next: string) => t('scan.renewChange', { label, old, new: next });
    const lines: string[] = [];
    if (na(draft.dosage) && sameStrength(draft.dosage, medicine.dosage ?? '') !== 'same') {
      lines.push(change(t('scan.strength'), na(medicine.dosage ?? '') ?? '—', draft.dosage.trim()));
    }
    const oldForm = medicine.dose_form ?? 'solid_oral';
    if (draft.doseForm !== oldForm) {
      lines.push(change(t('medications.doseForm'), t(`medications.doseForms.${oldForm}`), t(`medications.doseForms.${draft.doseForm}`)));
    }
    const oldUnits = medicine.units_per_dose ?? 1;
    if (Number(draft.unitsPerDose || 1) !== oldUnits) {
      lines.push(change(t('medications.unitsPerDose'), String(oldUnits), draft.unitsPerDose || '1'));
    }
    const schedule = medicine.schedule_time ?? {};
    const oldAsNeeded = medicine.prescription_meta?.as_needed === true;
    const takesTimes = timesPerDayOf(draft) > 0;
    const oldWhen = whenText(oldAsNeeded, schedule, schedule.custom_times ?? []);
    const newWhen = whenText(draft.asNeeded, takesTimes ? draft.slots : schedule, takesTimes ? draft.customTimes : schedule.custom_times ?? []);
    if (oldWhen !== newWhen) lines.push(change(t('scan.whenToTake'), oldWhen, newWhen));
    // The two overdose limits, as the server writes them: a number the card states always; with none, the default
    // from the dose times (null) when the dose times or the as-needed mark change; else the stored limit is kept.
    const clockTimes = (slots: Partial<Record<Slot, boolean>>, custom: string[]) =>
      JSON.stringify([...new Set([...TIME_SLOTS.filter((slot) => slots[slot] === true).map((slot) => PRESET_TIMES[slot]), ...custom])].sort());
    const wayChanged = (takesTimes && clockTimes(draft.slots, draft.customTimes) !== clockTimes(schedule, schedule.custom_times ?? []))
      || draft.asNeeded !== oldAsNeeded;
    const limits = doseLimits(draft);
    // Written as the Medications edit form writes them: the gap in hours, at most two decimals.
    const limitText = (key: 'min_interval_minutes' | 'max_daily_doses', value: number | null) => (value === null
      ? t('scan.limitDefault')
      : String(key === 'min_interval_minutes' ? Math.round((value / 60) * 100) / 100 : value));
    for (const [key, label] of [['min_interval_minutes', 'medications.minGapHours'], ['max_daily_doses', 'medications.maxDaily']] as const) {
      const stated = limits[key];
      const stored = medicine[key];
      const next = typeof stated === 'number' ? stated : wayChanged ? null : stored;
      if (next !== stored) lines.push(change(t(label), limitText(key, stored), limitText(key, next)));
    }
    if (someWeekdays(medicine)) lines.push(t('scan.renewDaysKept'));
    return lines;
  };

  const renderDraft = (draft: MedicineDraft, index: number) => {
    const locked = draft.status === 'saved' || draft.status === 'saving' || saving || discarding;
    const med = draft.source;
    const printed = [na(med.quantity), na(med.frequency_text ?? med.instructions), med.days ? t('scan.daysCount', { count: med.days }) : undefined]
      .filter(Boolean)
      .join(' · ');
    const timeCount = TIME_SLOTS.filter((slot) => draft.slots[slot]).length + draft.customTimes.length;
    const problem = draft.include && draft.status !== 'saved' ? problemText(draft) : null;
    const renewal = isRenewal(draft);
    // Repeated, same-bag and blocked cards can never be ticked; a renewal only once its medicine is known.
    const untickable = draft.kind === 'repeated' || draft.kind === 'same_bag' || !!draft.block || (renewal && !draft.renewal);
    // Why the card cannot be added (amber), or what a renewal asks of the patient (blue).
    const warning = draft.kind === 'repeated' ? 'scan.kindRepeated'
      : draft.kind === 'same_bag' ? 'scan.kindSameBag'
        : draft.block === 'expired' ? 'scan.blockExpired'
          : draft.block === 'ended' ? (renewal ? 'scan.blockEndedRenew' : 'scan.blockEnded') : null;
    const renewNotice = draft.kind === 'renew' ? 'scan.kindRenew'
      : draft.kind === 'renew_check' ? (draft.renewal ? 'scan.kindRenewCheck' : 'scan.renewPickFirst') : null;
    const matches = draft.kind === 'renew_check' && (draft.matchIds?.length ?? 0) > 1
      ? medicines.filter((med) => draft.matchIds?.includes(med.id))
      : [];
    const refill = draft.renewal ? lastRefills[draft.renewal.medId] : undefined;
    const tablets = draft.doseForm === 'solid_oral';
    // A renewal waiting for the patient (a tick, or first the pick of its medicine) is not faded like a card that
    // cannot be added.
    const faded = !draft.include && !(renewal && !draft.block && draft.status !== 'saved');
    return (
      <div
        key={index}
        id={`scan-card-${index}`}
        className={`bg-white rounded-2xl border shadow-sm p-4 space-y-3 transition-all ${
          faded ? 'border-gray-100 opacity-70' : 'border-gray-200'
        }`}
      >
        <div className="flex items-start justify-between gap-3">
          <label className="flex items-center gap-3 cursor-pointer">
            <input
              type="checkbox"
              className="w-5 h-5 accent-[#0057B8]"
              checked={draft.include}
              disabled={locked || untickable}
              onChange={(e) => {
                const include = e.target.checked;
                updateDraft(index, (d) => ({ ...d, include }));
                setAddError('');
                if (!include) finishIfAllSaved(drafts.map((d, i) => (i === index ? { ...d, include } : d)));
              }}
            />
            <span className="text-base font-medium text-gray-900">{t(renewal ? 'scan.renewTick' : 'scan.include')}</span>
          </label>
          <div className="flex items-center gap-2 shrink-0">
            <span className="text-sm text-gray-400">{t('scan.medicineNumber', { n: index + 1 })}</span>
            {lineOpenId && draft.status !== 'saved' && (
              <button
                onClick={() => {
                  const kept = sortCards(drafts.filter((_, i) => i !== index));
                  setDrafts(kept);
                  setAddError('');
                  finishIfAllSaved(kept);
                }}
                disabled={locked}
                aria-label={t('scan.removeMedicine', { n: index + 1 })}
                className="p-2 text-gray-400 hover:text-red-600 hover:bg-red-50 rounded-lg transition-colors disabled:opacity-60"
              >
                <Trash2 className="w-5 h-5" />
              </button>
            )}
          </div>
        </div>

        {renewNotice && (!draft.block || draft.renewal) && draft.status !== 'saved' && (
          <div className="p-3 bg-blue-50 border border-blue-100 rounded-xl flex items-start gap-2">
            <Info className="w-4 h-4 text-[#0057B8] shrink-0 mt-0.5" />
            <div className="text-sm text-gray-800 space-y-1">
              {/* A blocked renewal cannot be ticked: only the amber text below speaks; its figures stay here. */}
              {!draft.block && <p>{t(renewNotice)}</p>}
              {draft.renewal && (
                <>
                  <p>{t(tablets ? 'scan.renewPills' : 'scan.renewDoses', {
                    old: draft.renewal.oldPills, add: draft.renewal.addPills,
                    new: draft.renewal.oldPills + draft.renewal.addPills,
                  })}</p>
                  {draft.renewal.newLastDay !== '' && (
                    <p>{t('scan.renewLastDay', { old: draft.renewal.oldLastDay || '—', new: draft.renewal.newLastDay })}</p>
                  )}
                  {renewalChanges(draft).map((line) => <p key={line}>{line}</p>)}
                  {refill && <p className="text-gray-500">{t('scan.lastRefill', { date: refill })}</p>}
                  {refill === '' && addedDays[draft.renewal.medId] && (
                    <p className="text-gray-500">{t('scan.addedOn', { date: addedDays[draft.renewal.medId] })}</p>
                  )}
                </>
              )}
            </div>
          </div>
        )}

        {warning && draft.status !== 'saved' && (
          <div className="p-3 bg-amber-50 border border-amber-200 rounded-xl flex items-start gap-2">
            <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
            <p className="text-sm text-amber-800">{t(warning)}</p>
          </div>
        )}

        {matches.length > 0 && draft.status !== 'saved' && (
          <div>
            <label className={LABEL} htmlFor={`scan-which-${index}`}>{t('scan.renewWhich')}</label>
            <select
              id={`scan-which-${index}`}
              className={INPUT}
              value={draft.targetId ?? ''}
              disabled={locked}
              onChange={(e) => updateDraft(index, (d) => ({ ...d, targetId: e.target.value ? Number(e.target.value) : undefined }))}
            >
              <option value="">—</option>
              {matches.map((med) => (
                <option key={med.id} value={med.id}>
                  {[med.name, na(med.dosage ?? ''), `${t('scan.stock')} ${med.pills_remaining}`,
                    med.use_before ? `${t('scan.lastDay')} ${med.use_before}` : undefined].filter(Boolean).join(' · ')}
                </option>
              ))}
            </select>
          </div>
        )}

        <div>
          <label className={LABEL} htmlFor={`scan-name-${index}`}>{t('medications.name')}</label>
          <input
            id={`scan-name-${index}`}
            className={INPUT}
            value={draft.name}
            disabled={locked}
            onChange={(e) => updateDraft(index, (d) => ({ ...d, name: e.target.value }))}
          />
          {printed && (
            <p className="text-sm text-gray-500 mt-1">
              {t('scan.onPaper')}: {printed}
            </p>
          )}
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className={LABEL} htmlFor={`scan-dosage-${index}`}>{t('scan.strength')}</label>
            <input
              id={`scan-dosage-${index}`}
              className={INPUT}
              value={draft.dosage}
              disabled={locked}
              onChange={(e) => updateDraft(index, (d) => ({ ...d, dosage: e.target.value }))}
            />
          </div>
          <div>
            <label className={LABEL} htmlFor={`scan-form-${index}`}>{t('medications.doseForm')}</label>
            <select
              id={`scan-form-${index}`}
              className={INPUT}
              value={draft.doseForm}
              disabled={locked}
              onChange={(e) => updateDraft(index, (d) => ({ ...d, doseForm: e.target.value as DoseForm }))}
            >
              {DOSE_FORMS.map((form) => (
                <option key={form} value={form}>{t(`medications.doseForms.${form}`)}</option>
              ))}
            </select>
          </div>
          <div>
            <label className={LABEL} htmlFor={`scan-stock-${index}`}>
              {/* On a renewal card the field holds this bag's pills, which are added to those on hand. */}
              {renewal
                ? t(tablets ? 'scan.renewBagPills' : 'scan.renewBagDoses')
                : t(tablets ? 'scan.stock' : 'scan.stockDoses')}
            </label>
            <input
              id={`scan-stock-${index}`}
              className={INPUT}
              type="number"
              inputMode="decimal"
              min={0}
              step="0.5"
              value={draft.stock}
              disabled={locked}
              onChange={(e) => updateDraft(index, (d) => ({ ...d, stock: e.target.value }))}
            />
          </div>
          <div>
            <label className={LABEL} htmlFor={`scan-units-${index}`}>{t('medications.unitsPerDose')}</label>
            <input
              id={`scan-units-${index}`}
              className={INPUT}
              type="number"
              inputMode="decimal"
              min={0.25}
              step="0.25"
              value={draft.unitsPerDose}
              disabled={locked}
              onChange={(e) => updateDraft(index, (d) => ({ ...d, unitsPerDose: e.target.value }))}
            />
          </div>
          {draft.asNeeded ? (
            <div>
              {/* As needed: the daily maximum for overdose protection; it never sets dose times or reminders. */}
              <label className={LABEL} htmlFor={`scan-max-${index}`}>{t('scan.maxDaily')}</label>
              <input
                id={`scan-max-${index}`}
                className={INPUT}
                type="number"
                inputMode="numeric"
                min={1}
                max={24}
                value={draft.maxDaily}
                disabled={locked}
                onChange={(e) => updateDraft(index, (d) => ({ ...d, maxDaily: e.target.value }))}
              />
            </div>
          ) : (
            <div>
              <label className={LABEL} htmlFor={`scan-times-${index}`}>{t('scan.timesPerDay')}</label>
              <input
                id={`scan-times-${index}`}
                className={INPUT}
                type="number"
                inputMode="numeric"
                min={1}
                max={8}
                value={draft.timesPerDay}
                disabled={locked}
                onChange={(e) => updateDraft(index, (d) => withTimesPerDay(d, e.target.value))}
              />
            </div>
          )}
          <div>
            <label className={LABEL} htmlFor={`scan-days-${index}`}>{t('scan.days')}</label>
            <input
              id={`scan-days-${index}`}
              className={INPUT}
              type="number"
              inputMode="numeric"
              min={1}
              max={365}
              value={draft.days}
              disabled={locked}
              onChange={(e) => updateDraft(index, (d) => withDays(d, e.target.value, start))}
            />
          </div>
        </div>

        <div>
          <div className="flex items-center gap-2 mb-2">
            <Clock className="w-4 h-4 text-[#0057B8]" />
            <span className="text-sm text-gray-500">{t('scan.whenToTake')}</span>
            {draft.asNeeded && (
              <span className="px-2.5 py-1 bg-amber-50 text-amber-800 text-sm rounded-full">
                {/^\d+$/.test(draft.maxDaily.trim()) && Number(draft.maxDaily) > 0
                  ? t('scan.asNeededMax', { count: Number(draft.maxDaily) })
                  : t('medications.asNeeded')}
              </span>
            )}
          </div>
          <label className="flex items-center gap-2 mb-2 text-base text-gray-700 cursor-pointer">
            <input
              type="checkbox"
              className="w-4 h-4 accent-[#0057B8]"
              checked={draft.asNeeded}
              disabled={locked}
              onChange={(e) => updateDraft(index, (d) => withAsNeeded(d, e.target.checked))}
            />
            {t('scan.asNeeded')}
          </label>
          <div className="grid grid-cols-3 gap-2">
            {SLOTS.map((slot) => (
              <label
                key={slot}
                className={`flex items-center gap-2 px-3 py-2 rounded-xl border text-base cursor-pointer ${
                  draft.slots[slot] ? 'bg-blue-50 border-[#0057B8] text-[#0057B8]' : 'bg-gray-50 border-gray-200 text-gray-700'
                }`}
              >
                <input
                  type="checkbox"
                  className="w-4 h-4 accent-[#0057B8]"
                  checked={draft.slots[slot]}
                  disabled={locked}
                  onChange={(e) => updateDraft(index, (d) => withSlot(d, slot, e.target.checked))}
                />
                {t(`scan.slots.${slot}`)}
              </label>
            ))}
          </div>
          {draft.customTimes.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 mt-2">
              <span className="text-sm text-gray-500">{t('medications.customTimes')}:</span>
              {draft.customTimes.map((time) => (
                <button
                  key={time}
                  type="button"
                  disabled={locked}
                  onClick={() => updateDraft(index, (d) => withoutCustomTime(d, time))}
                  aria-label={t('medications.removeTime', { time })}
                  className="flex items-center gap-1 px-2.5 py-1 bg-blue-50 text-[#0057B8] text-sm rounded-full disabled:opacity-60"
                >
                  {time}
                  <X className="w-3 h-3" />
                </button>
              ))}
            </div>
          )}
          {med.schedule_source === 'icons' && (
            <p className="text-sm text-gray-500 mt-2">{t('scan.fromIcons')}</p>
          )}
          {!draft.asNeeded && (med.interval_hours ?? 0) > 24 && (
            <p className="text-sm text-amber-700 mt-2">
              {t('scan.everyFewDays', { days: Math.round((med.interval_hours ?? 48) / 24) })}
            </p>
          )}
          {timeCount === 0 && !draft.asNeeded && (
            <p className="text-sm text-amber-700 mt-2">{t('scan.noSchedule')}</p>
          )}
        </div>

        {/* A renewal's new last day comes from the days (shown above, old and new). */}
        {!renewal && <div>
          <label className={LABEL} htmlFor={`scan-last-${index}`}>{t('scan.lastDay')}</label>
          <input
            id={`scan-last-${index}`}
            className={INPUT}
            type="date"
            value={draft.lastDay}
            disabled={locked}
            onChange={(e) => updateDraft(index, (d) => ({ ...d, lastDay: e.target.value }))}
          />
          {/* A card that cannot be added gets no reminders: the box above says what applies. */}
          {!untickable && (
            <p className="text-sm mt-1 text-gray-500">
              {draft.lastDay === '' ? t('scan.noLastDay') : t('scan.remindersUntil', { date: draft.lastDay })}
            </p>
          )}
        </div>}

        {!autoRecordable(draft) && (
          <div className="flex items-start gap-2 text-sm text-gray-600">
            <Info className="w-4 h-4 text-[#0057B8] shrink-0 mt-0.5" />
            <span>{t('medications.reachyConfirmHint')}</span>
          </div>
        )}

        {na(med.warning) && med.warning !== sharedWarning && (
          <div className="p-3 bg-amber-50 border border-amber-200 rounded-xl flex items-start gap-2">
            <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
            <p className="text-sm text-amber-800">{med.warning}</p>
          </div>
        )}
        {(na(med.pill_description) || na(med.clinical_uses)) && (
          <div className="text-sm text-gray-600 space-y-1">
            {na(med.pill_description) && <p>{t('scan.appearance')}: {med.pill_description}</p>}
            {na(med.clinical_uses) && <p>{t('scan.clinicalUses')}: {med.clinical_uses}</p>}
          </div>
        )}

        {problem && <p className="text-sm text-red-600">{problem}</p>}
        {draft.status === 'saved' && (
          <p className="text-sm text-green-700 flex items-center gap-1">
            <Check className="w-4 h-4" />
            {t('scan.saved')}
          </p>
        )}
        {/* Found stored by its token after the patient changed it: what shows is what was sent, and it says so. */}
        {draft.status === 'saved' && draft.errorKey === 'scan.savedAsSent' && (
          <p className="text-sm text-[#0057B8] flex items-start gap-1">
            <Info className="w-4 h-4 shrink-0 mt-0.5" />
            {t('scan.savedAsSent')}
          </p>
        )}
        {draft.status === 'failed' && (
          <p className="text-sm text-red-600">{t(draft.errorKey ?? 'scan.saveOneFailed')}</p>
        )}
        {/* A renewal refused as the same bag is settled; once the sort makes it a same-bag card, the amber notice says it. */}
        {isSettled(draft) && draft.kind !== 'same_bag' && (
          <p className="text-sm text-red-600">{t('scan.renewSameBag')}</p>
        )}
      </div>
    );
  };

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
  const shownDetails = details.filter(([, value]) => value);

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-between">
        <h2 className="text-xl font-semibold text-gray-900">{t('scan.title')}</h2>
        <button
          onClick={() => navigate('/dashboard')}
          aria-label={t('scan.close')}
          className="p-2 text-gray-400 hover:text-gray-600 hover:bg-gray-100 rounded-lg transition-colors"
        >
          <X className="w-5 h-5" />
        </button>
      </div>

      {/* Medicine photos sent on LINE, read and waiting */}
      {lineDrafts.length > 0 && (
        <div className="space-y-2">
          {lineDrafts.map((row) => (
            <div key={row.id} className="flex items-center justify-between gap-3 p-3 bg-green-50 border border-green-200 rounded-xl">
              <span className="text-base text-gray-900">
                {t('scan.fromLine', { count: row.count, time: clockTime(row.created_at) })}
              </span>
              <button
                onClick={() => openLineDraft(row.id)}
                disabled={saving || discarding}
                className="px-4 py-2 bg-[#0057B8] text-white text-base rounded-xl font-medium hover:bg-[#003D82] active:scale-95 transition-all touch-target-large"
              >
                {t('scan.openLine')}
              </button>
            </div>
          ))}
        </div>
      )}
      {/* Outside the rows: the list that failed to open is often the only one, so no row is left to show it in */}
      {lineError && <p role="alert" className="text-base text-red-600">{lineError}</p>}

      {/* Camera / Preview */}
      <div className="relative aspect-[4/3] bg-gray-900 rounded-2xl overflow-hidden shadow-sm hover:shadow-md transition-all duration-300">
        {!capturedImage ? (
          <>
            <video
              ref={videoRef}
              autoPlay
              playsInline
              className="w-full h-full object-cover"
            />

            {/* No stream yet — start prompt */}
            {!stream && (
              <div className="absolute inset-0 flex flex-col items-center justify-center text-white">
                <Camera className="w-12 h-12 mb-3 opacity-60" />
                <p className="text-base opacity-80 mb-4">{t('scan.instructions')}</p>
                <button
                  onClick={() => startCamera()}
                  className="px-6 py-4 bg-[#0057B8] rounded-xl text-base font-medium hover:bg-[#003D82] active:scale-95 transition-all flex items-center gap-2 touch-target-large"
                >
                  <ScanIcon className="w-4 h-4" />
                  {t('scan.capture')}
                </button>
              </div>
            )}

            {/* Stream active */}
            {stream && (
              <>
                {/* Corner brackets for alignment */}
                <div className="absolute inset-6 pointer-events-none">
                  <div className="absolute top-0 left-0 w-8 h-8 border-t-2 border-l-2 border-white/60 rounded-tl-lg" />
                  <div className="absolute top-0 right-0 w-8 h-8 border-t-2 border-r-2 border-white/60 rounded-tr-lg" />
                  <div className="absolute bottom-0 left-0 w-8 h-8 border-b-2 border-l-2 border-white/60 rounded-bl-lg" />
                  <div className="absolute bottom-0 right-0 w-8 h-8 border-b-2 border-r-2 border-white/60 rounded-br-lg" />
                </div>

                {/* Instruction overlay */}
                <div className="absolute top-16 left-0 right-0 text-center">
                  <p className="text-white text-base font-medium bg-black/30 inline-block px-4 py-1.5 rounded-full backdrop-blur-sm">
                    {t('scan.alignFrame')}
                  </p>
                </div>

                {/* Top controls */}
                <div className="absolute top-4 left-4 right-4 flex justify-between">
                  <button
                    onClick={() => navigate('/dashboard')}
                    aria-label={t('scan.close')}
                    className="w-10 h-10 bg-black/40 backdrop-blur-sm rounded-full flex items-center justify-center text-white hover:bg-black/60 transition-colors"
                  >
                    <X className="w-5 h-5" />
                  </button>
                  <div className="flex gap-2">
                    <button
                      onClick={() => setFlashOn(!flashOn)}
                      aria-label={t('scan.flash')}
                      className={`w-10 h-10 backdrop-blur-sm rounded-full flex items-center justify-center transition-colors ${
                        flashOn ? 'bg-[#0057B8] text-white' : 'bg-black/40 text-white hover:bg-black/60'
                      }`}
                    >
                      <Zap className="w-5 h-5" />
                    </button>
                    <button
                      onClick={switchCamera}
                      aria-label={t('scan.switchCamera')}
                      className="w-10 h-10 bg-black/40 backdrop-blur-sm rounded-full flex items-center justify-center text-white hover:bg-black/60 transition-colors"
                    >
                      <SwitchCamera className="w-5 h-5" />
                    </button>
                  </div>
                </div>

                {/* Capture shutter */}
                <div className="absolute bottom-6 left-0 right-0 flex justify-center">
                  <button
                    onClick={capture}
                    aria-label={t('scan.capture')}
                    className="w-16 h-16 bg-white rounded-full border-4 border-[#0057B8] flex items-center justify-center shadow-lg active:scale-95 transition-transform"
                  >
                    <div className="w-12 h-12 bg-[#0057B8] rounded-full" />
                  </button>
                </div>
              </>
            )}
          </>
        ) : (
          <img src={capturedImage} alt={t('scan.capturedPhoto')} className="w-full h-full object-cover" />
        )}
      </div>

      {/* Post-capture actions */}
      {capturedImage && !parsed && !parsing && (
        <div className="flex gap-3">
          <button
            onClick={retake}
            className="flex-1 py-4 bg-gray-100 text-gray-700 text-base rounded-xl font-medium hover:bg-gray-200 active:scale-95 transition-all flex items-center justify-center gap-2 touch-target-large"
          >
            <RotateCcw className="w-4 h-4" />
            {t('scan.retake')}
          </button>
          <button
            onClick={parseImage}
            className="flex-1 py-4 bg-[#0057B8] text-white text-base rounded-xl font-medium hover:bg-[#003D82] active:scale-95 transition-all flex items-center justify-center gap-2 touch-target-large"
          >
            <ScanIcon className="w-4 h-4" />
            {t('scan.confirm')}
          </button>
        </div>
      )}

      {/* Parsing spinner */}
      {parsing && (
        <div className="flex flex-col items-center py-8 gap-3">
          <Loader2 className="w-8 h-8 text-[#0057B8] animate-spin" />
          <p className="text-gray-600 text-base">{t('scan.parsing')}</p>
        </div>
      )}

      {/* Error */}
      {parseError && (
        <div className="p-4 bg-red-50 border border-red-200 rounded-xl text-base text-red-600 flex items-center gap-2">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          {parseError}
        </div>
      )}

      {/* Every medicine found, each an editable card */}
      {parsed && !parsing && (
        <div id="scan-cards" className="space-y-4 scroll-mt-20">
          <div className="flex items-start gap-3">
            <Pill className="w-5 h-5 text-[#0057B8] mt-0.5 shrink-0" />
            <div>
              <p className="font-semibold text-gray-900 text-base">
                {t('scan.foundMedicines', { count: drafts.length })}
              </p>
              <p className="text-sm text-gray-500">{t('scan.checkAgainstPaper')}</p>
              {lineOpenId && lineLeft && (
                <p className="text-sm text-gray-500 flex items-center gap-1 mt-1">
                  <Clock className="w-4 h-4" />
                  {t('scan.lineTimeLeft', lineLeft)}
                </p>
              )}
            </div>
          </div>

          {sharedWarning && (
            <div className="p-3 bg-amber-50 border border-amber-200 rounded-xl flex items-start gap-2">
              <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
              <p className="text-sm text-amber-800">{sharedWarning}</p>
            </div>
          )}

          {drafts.map(renderDraft)}

          {lineOpenId && !allSaved && (
            <button
              onClick={addBlankDraft}
              disabled={saving || discarding}
              className="w-full py-3 border border-dashed border-gray-300 text-gray-700 text-base rounded-xl font-medium hover:bg-gray-50 active:scale-95 transition-all flex items-center justify-center gap-2 touch-target-large disabled:opacity-60"
            >
              <Plus className="w-4 h-4" />
              {t('scan.addMedicine')}
            </button>
          )}

          {/* Prescription details */}
          {shownDetails.length > 0 && (
            <div className="bg-white rounded-2xl border border-gray-100 shadow-sm px-5 py-4 space-y-2">
              <div className="flex items-center gap-2 mb-2">
                <Building2 className="w-4 h-4 text-[#0057B8]" />
                <p className="text-sm text-gray-500">{t('scan.details')}</p>
              </div>
              {shownDetails.map(([label, value]) => (
                <div key={label} className="flex justify-between gap-3 text-sm">
                  <span className="text-gray-500">{label}</span>
                  <span className="text-gray-900 font-medium text-right max-w-[60%]">{value}</span>
                </div>
              ))}
              {(() => {
                const exp = getExpiryStatus(parsed.use_before);
                if (exp.status !== 'expired' && exp.status !== 'soon') return null;
                const msg =
                  exp.status === 'expired'
                    ? t('medications.expiredOn', { date: exp.iso })
                    : exp.daysLeft === 0
                      ? t('medications.expiresToday', { date: exp.iso })
                      : t('medications.expiresInDays', { days: exp.daysLeft, date: exp.iso });
                return (
                  <div className="mt-2 p-3 bg-amber-50 border border-amber-200 rounded-xl flex items-start gap-2">
                    <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
                    <p className="text-sm text-amber-800">{msg}</p>
                  </div>
                );
              })()}
            </div>
          )}

          {/* Actions */}
          {allSaved ? (
            <div className="space-y-3">
              <div className="py-4 px-3 bg-green-50 text-green-700 text-base rounded-xl font-medium text-center">
                <p className="flex items-center justify-center gap-2">
                  <Check className="w-4 h-4" />
                  {t('scan.savedAll', { count: savedCount })}
                </p>
                {waitingCount > 0 && <p className="mt-1 text-sm">{t('scan.renewalsWaiting', { count: waitingCount })}</p>}
              </div>
              <div className="flex gap-3">
                <button
                  onClick={() => navigate('/medications')}
                  className="flex-1 py-4 bg-[#0057B8] text-white text-base rounded-xl font-medium hover:bg-[#003D82] active:scale-95 transition-all touch-target-large"
                >
                  {t('scan.viewMedications')}
                </button>
                <button
                  onClick={retake}
                  className="flex-1 py-4 bg-gray-100 text-gray-700 text-base rounded-xl font-medium hover:bg-gray-200 active:scale-95 transition-all touch-target-large"
                >
                  {t('scan.scanAnother')}
                </button>
              </div>
            </div>
          ) : (
            <div className="space-y-3">
            {addError && (
              <div role="alert" className="p-3 bg-red-50 border border-red-200 rounded-xl text-base text-red-600 flex items-center gap-2">
                <AlertTriangle className="w-4 h-4 shrink-0" />
                {addError}
              </div>
            )}
            <div className="flex gap-3">
              <button
                onClick={addSelected}
                disabled={saving || discarding || selected.length === 0}
                className="flex-1 py-4 bg-[#0057B8] text-white text-base rounded-xl font-medium hover:bg-[#003D82] active:scale-95 transition-all flex items-center justify-center gap-2 touch-target-large disabled:opacity-60"
              >
                {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : <Check className="w-4 h-4" />}
                {t('scan.addSelected', { count: selected.length })}
              </button>
              <button
                onClick={retake}
                disabled={saving}
                className="flex-1 py-4 bg-gray-100 text-gray-700 text-base rounded-xl font-medium hover:bg-gray-200 active:scale-95 transition-all touch-target-large disabled:opacity-60"
              >
                {t('scan.scanAnother')}
              </button>
            </div>
            {lineOpenId && (confirmDiscard ? (
              <div role="alertdialog" aria-labelledby="scan-discard-question" className="p-4 bg-red-50 border border-red-200 rounded-xl space-y-3">
                <p id="scan-discard-question" className="text-base text-red-800">{t('scan.discardConfirm')}</p>
                <div className="flex gap-3">
                  <button
                    onClick={discardLineDraft}
                    disabled={discarding || saving}
                    className="flex-1 py-3 bg-red-600 text-white text-base rounded-xl font-medium hover:bg-red-700 active:scale-95 transition-all flex items-center justify-center gap-2 touch-target-large disabled:opacity-60"
                  >
                    {discarding && <Loader2 className="w-4 h-4 animate-spin" />}
                    {t('scan.discardYes')}
                  </button>
                  <button
                    autoFocus
                    onClick={() => setConfirmDiscard(false)}
                    disabled={discarding}
                    className="flex-1 py-3 bg-white border border-gray-200 text-gray-700 text-base rounded-xl font-medium hover:bg-gray-50 active:scale-95 transition-all touch-target-large disabled:opacity-60"
                  >
                    {t('scan.discardNo')}
                  </button>
                </div>
              </div>
            ) : (
              <button
                onClick={() => setConfirmDiscard(true)}
                disabled={saving}
                className="w-full py-3 text-red-600 text-base rounded-xl font-medium border border-red-200 hover:bg-red-50 active:scale-95 transition-all flex items-center justify-center gap-2 touch-target-large disabled:opacity-60"
              >
                <Trash2 className="w-4 h-4" />
                {t('scan.discardAll')}
              </button>
            ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
