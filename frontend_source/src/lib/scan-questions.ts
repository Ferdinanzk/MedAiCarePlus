// scan-questions.ts: what the Scan page still has to ask about one medicine. A value the photo did not give, or one the
// page had to assume (one tablet a time, a course that starts today), is a question to the patient, never a fact. The
// only owner of which question comes next (tests/scan-questions.unit.ts).
import {
  TIME_SLOTS, cardProblem, courseStart, draftFrom, timesPerDayOf, type DraftProblem, type MedicineDraft, type ScanResult,
} from './scan.ts';
import { byMouth, lacksTime } from './when-taken.ts';

export type Question = 'name' | 'which' | 'times' | 'amount' | 'most' | 'meals' | 'days' | 'start' | 'stock';

/** The question that mends each problem which keeps a card from being saved. */
export const MENDED_BY: Record<DraftProblem, Question> = {
  name: 'name', stock: 'stock', stockLow: 'stock', unitsPerDose: 'amount', maxDaily: 'most', days: 'days',
  tooManyTimes: 'times', lastDay: 'days', lastDayPast: 'days',
};

/**
 * Everything about a card that was not read, or only assumed, in the order it is asked. A plain renewal changes neither
 * how the medicine is taken nor asks about it; a "check first" one writes the card's way, except dose times the paper
 * does not give (the stored ones stay), so it asks for the rest.
 */
export function unread(draft: MedicineDraft, result: ScanResult): Question[] {
  const { source, slots, renewal } = draft;
  const plain = draft.kind === 'renew';
  const check = draft.kind === 'renew_check';
  // A renewal without dose times keeps the stored times with their meal marks.
  const writesTimes = !plain && !(check && timesPerDayOf(draft) === 0);
  const noDays = draft.days.trim() === '';
  const questions: [Question, boolean][] = [
    ['name', draft.name.trim() === ''],
    ['which', check && !renewal],
    ['times', !plain && !check && lacksTime({ times: timesPerDayOf(draft), asNeeded: draft.asNeeded })],
    ['amount', !plain && draft.doseForm === 'solid_oral' && source.units_per_dose == null],
    ['most', !plain && draft.asNeeded && draft.maxDaily.trim() === ''],
    ['meals', writesTimes && byMouth(draft.doseForm) && !slots.before_meals && !slots.after_meals],
    // A renewal without days keeps the old last day, though there are pills for longer.
    ['days', noDays && (check ? !!renewal && renewal.newLastDay === '' && renewal.oldLastDay !== '' : !plain && !draft.asNeeded)],
    // Neither date was read: the course was counted from today.
    ['start', !plain && !check && !draft.asNeeded && !noDays && courseStart(result, '') === ''],
    ['stock', draft.stock.trim() === ''],
  ];
  return questions.filter(([, open]) => open).map(([question]) => question);
}

/** An amount each time that was not read: one tablet is only the page's guess, and so is one unit of drops or a cream. */
export const amountGuessed = ({ source }: MedicineDraft) => source.units_per_dose == null;

/**
 * What the page knows about how a medicine was read, for the badge beside its name. 'all': the photo gave every value
 * (never that each is right: the patient still compares it with the bag). It is decided from the medicine as the photo
 * gave it, so nothing that was typed or answered since can turn into "read". 'amount': how much to take was not read, or
 * only assumed. 'some': something else was not. null: the patient filled it in, or nothing is said.
 */
export function howRead(draft: MedicineDraft, result: ScanResult, today: string, answered: ReadonlySet<Question>): 'all' | 'amount' | 'some' | null {
  if (draft.kind === 'repeated' || draft.kind === 'same_bag' || draft.block) return null;
  const photo = draftFrom(draft.source, result, today);
  if (unread(photo, result).length === 0 && !amountGuessed(photo) && !timesSuggested(photo)) return 'all';
  if (draft.kind !== 'renew' && amountGuessed(draft) && !answered.has('amount')) return 'amount';
  // Which of two medicines a bag is for is asked too, but it is no value of the bag.
  return unread(draft, result).some((question) => question !== 'which' && !answered.has(question)) ? 'some' : null;
}

/** Words with which a bag names a time of day (read by the server, app/services/ocr_parsing.py; here only for a note). */
const NAMES_A_TIME = /[早晨午晚夜睡餐]|\b(?:HS|QAM|QPM|AM|PM|AC|PC)\b|morning|noon|evening|night|bed/i;

/** The dose times are still the ones that came with the photo. */
export function timesAsRead({ source, slots, customTimes }: MedicineDraft): boolean {
  const schedule = source.schedule_time ?? {};
  return TIME_SLOTS.some((slot) => slots[slot]) && TIME_SLOTS.every((slot) => slots[slot] === (schedule[slot] === true))
    && customTimes.join() === (schedule.custom_times ?? []).join();
}

/** The bag gives only a number of doses a day, and the dose times on the card are the usual ones for it: said so. */
export function timesSuggested(draft: MedicineDraft): boolean {
  const { source, asNeeded, kind } = draft;
  return source.schedule_source === 'text' && !asNeeded && kind !== 'renew' && timesAsRead(draft)
    && !NAMES_A_TIME.test(`${source.frequency_text ?? ''} ${source.instructions ?? ''}`);
}

/**
 * The one question to ask now, or null. `answered`: what the patient already answered about this medicine (one medicine's
 * answer says nothing about another), also with "the bag does not say"; that never settles a value the medicine cannot be
 * saved without, a time included (or "only when needed"). A card that cannot be added asks nothing.
 */
export function openQuestion(
  draft: MedicineDraft, result: ScanResult, today: string, answered: ReadonlySet<Question>,
): Question | null {
  if (draft.status === 'saved' || draft.kind === 'repeated' || draft.kind === 'same_bag' || draft.block) return null;
  const problem = cardProblem(draft, today);
  const mend = problem ? MENDED_BY[problem] : null;
  return unread(draft, result).find((question) => question === 'name' || question === 'which' || question === 'times' || question === mend
    || !answered.has(question)) ?? mend;
}
