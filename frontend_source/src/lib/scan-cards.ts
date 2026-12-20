// scan-cards.ts: what state a card of the Scan page is in. The rules that sort the cards are scan.ts's; these only read
// what it and the saves left on a card.
import { TIME_SLOTS, medicationPayload, renewalPayload, sameName, sameStrength, timesPerDayOf } from './scan';
import type { ActiveMedicine, MedicineDraft, ScanResult, ScannedMedicine } from './scan';
import { savesOf, whyWaiting, type Save } from './unanswered';

/** A renewal card answered 409 same_bag: settled (the bag was counted before), never failed. */
export const isSettled = (draft: MedicineDraft) => draft.status === 'idle' && draft.errorKey === 'scan.renewSameBag';

/** A card whose save had no answer (lib/unanswered.ts): it may be stored, so it goes again as it was sent and nothing of it
 *  can be changed until the server has spoken about it. The reasons (whyWaiting) all begin the same. */
export const isUnanswered = (draft: MedicineDraft) => draft.status === 'failed' && !!draft.errorKey?.startsWith('medications.unanswered');

/** What is kept of a card that was sent: the card, its token, and the paper it was read from. */
export interface SentCard { draft: MedicineDraft; token: string; paper: ScanResult }
export const SCAN = 'scan';
/** The sent cards without an answer, also of earlier papers; with a token, those of one bag. */
export const sentCards = (token?: string) => savesOf<SentCard>(SCAN).filter(({ values }) => token === undefined || values.token === token);

/** Each card's last save, by the paper's medicine the card was made from. */
const lastSaves = new WeakMap<ScannedMedicine, Save<SentCard>>();
export const lastSave = ({ source }: MedicineDraft) => lastSaves.get(source);
export const keepSave = ({ source }: MedicineDraft, save: Save<SentCard>) => { lastSaves.set(source, save); };

/** The paper a card was read from: a card without an answer comes back on another photo of its bag, as it was sent. */
export const paperOf = (draft: MedicineDraft, shown: ScanResult) => lastSave(draft)?.values.paper ?? shown;

/** The card of an unanswered save, as it was sent. */
export function unansweredCard(save: Save<SentCard>): MedicineDraft {
  keepSave(save.values.draft, save);
  return { ...save.values.draft, include: true, status: 'failed', errorKey: whyWaiting(save.status) };
}

/**
 * For each card of a paper that is opened: the save of an earlier time that may have stored this very bag, if there is one.
 * By its token (a line of the same LINE list), else the same medicine in the same strength, as read or as corrected.
 */
export function earlierSaves(cards: MedicineDraft[], tokenOf: (draft: MedicineDraft) => string): (Save<SentCard> | undefined)[] {
  const tokens = cards.map(tokenOf);
  let left = sentCards().sort((a, b) => Number(a.aside) - Number(b.aside));   // the one that waits comes first
  const take = (match: (sent: SentCard) => boolean) => {
    const save = left.find(({ values }) => match(values));
    left = left.filter(({ values }) => values.token !== save?.values.token);   // one card for each bag
    return save;
  };
  const same = (name: string, strength: string, draft: MedicineDraft) =>
    sameName(name, draft.name) && sameStrength(strength, draft.dosage) !== 'different';
  const found = tokens.map((token) => take((sent) => sent.token === token));
  return found.map((save, index) => save ?? take(({ draft, token }) => !tokens.includes(token)
    && (same(draft.source.med_name, draft.source.dosage, cards[index]) || same(draft.name, draft.dosage, cards[index]))));
}

export const isRenewal = (draft: MedicineDraft) => draft.kind === 'renew' || draft.kind === 'renew_check';

export type SentBody = ReturnType<typeof medicationPayload>;

/**
 * The body a card's post sends (without its token). It is also what the page shows as the medicine's values: the patient
 * confirms what will be stored, and the words read from the photo stand apart (scan-words.printedText).
 */
export function sentBody(draft: MedicineDraft, result: ScanResult): SentBody {
  const paper = paperOf(draft, result);
  return isRenewal(draft) && draft.renewal ? renewalPayload(draft, paper) : medicationPayload(draft, paper);
}

/** Whether the medicine will have dose times, so reminders: the card's, or on a renewal without any the stored ones. */
export function hasDoseTimes(draft: MedicineDraft, medicines: ActiveMedicine[]): boolean {
  if (timesPerDayOf(draft) > 0) return true;
  const stored = isRenewal(draft) ? medicines.find((med) => med.id === draft.renewal?.medId)?.schedule_time : null;
  return !!stored && (TIME_SLOTS.some((slot) => stored[slot] === true) || (stored.custom_times ?? []).length > 0);
}

/** Repeated, same-bag and blocked cards can never be ticked; a renewal only once its medicine is known. */
export const cannotBeTicked = (draft: MedicineDraft) =>
  draft.kind === 'repeated' || draft.kind === 'same_bag' || !!draft.block || (isRenewal(draft) && !draft.renewal);

/** A renewal card the patient could still tick (or pick, then tick): it waits for them. */
export const waitsForTick = (draft: MedicineDraft) =>
  isRenewal(draft) && !draft.block && draft.status !== 'saved' && !isSettled(draft);

/**
 * Whether a LINE list is done: something saved or settled as the same bag, no card failed, no unsaved card ticked,
 * and no renewal left waiting for a tick.
 */
export const listDone = (cards: MedicineDraft[]) => cards.some((d) => d.status === 'saved' || isSettled(d))
  && !cards.some((d) => d.status === 'failed')
  && !cards.some((d) => d.include && d.status !== 'saved')
  && !cards.some(waitsForTick);

/** Whether a renewal would now change other figures than the ones the patient saw when ticking. */
export const sameRenewal = (before: MedicineDraft['renewal'], after: MedicineDraft['renewal']) =>
  before?.medId === after?.medId && before?.addPills === after?.addPills && before?.oldPills === after?.oldPills
  && before?.oldLastDay === after?.oldLastDay && before?.newLastDay === after?.newLastDay;

let made = 0;
const keys = new WeakMap<ScannedMedicine, number>();

/** A key for a card that stays its own through every change (a card keeps its `source`), also when others leave the list. */
export function cardKey({ source }: MedicineDraft): number {
  if (!keys.has(source)) keys.set(source, ++made);
  return keys.get(source) as number;
}

/** An empty medicine for "Add a medicine" on a LINE list: the patient types what the photo missed. */
export const BLANK_MEDICINE: ScannedMedicine = {
  med_name: '', dosage: '', quantity: '', pill_count: null, instructions: '', amount_each_intake: '',
  schedule_time: {}, schedule_source: 'none', stock: null, total_intake: '', intake_time_label: '', warning: '',
  pill_description: '', clinical_uses: '', manufacturer: '',
};

/** A card made from BLANK_MEDICINE: nothing on it was read from a photo. */
export const isTyped = (draft: MedicineDraft) => draft.source.med_name === '' && draft.source.schedule_source === 'none';
