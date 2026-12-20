/** One person of /api/family/contacts. */
export interface FamilyContact {
  id: number;
  name: string;
  /** 'user': the patient's own LINE; anything else is family. */
  relationship: string;
  line_id: string | null;
  /** The person sent the code to our LINE, so messages reach them. */
  verified: boolean;
  verified_at?: string | null;
  notify_missed: boolean;
  notify_taken: boolean;
  notify_emotion: boolean;
  notify_weekly: boolean;
  share_summary: boolean;
}

export type MessageKind = 'notify_missed' | 'notify_taken' | 'notify_emotion' | 'notify_weekly' | 'share_summary';

/** What the server is sent for a new or a changed person. */
export type FamilyForm = { name: string; relationship: string } & Record<MessageKind, boolean>;

export const NEW_PERSON: FamilyForm = {
  name: '', relationship: 'family',
  notify_missed: true, notify_taken: true, notify_emotion: true, notify_weekly: false, share_summary: false,
};

export const formOf = (contact: FamilyContact): FamilyForm => ({
  name: contact.name,
  relationship: contact.relationship || 'family',
  notify_missed: contact.notify_missed,
  notify_taken: contact.notify_taken,
  notify_emotion: contact.notify_emotion,
  notify_weekly: contact.notify_weekly,
  share_summary: !!contact.share_summary,
});

/** The steps of adding somebody: who and name only for a new person, then everybody adds our LINE and sends the code. */
export const STEPS = ['who', 'name', 'friend', 'code'] as const;
export type Step = typeof STEPS[number] | 'done';

/** The family messages that are switched off for everybody in Settings. */
export type SwitchedOff = Partial<Record<MessageKind, boolean>>;

/** Characters of a code that look alike when somebody copies it by hand, and the words that tell them apart. */
const LOOKALIKES = [['0', 'zero'], ['O', 'letterO'], ['1', 'one'], ['I', 'letterI']] as const;

/** The lookalikes in a code, as i18n keys of family.lookalike.*. */
export const lookalikes = (code: string): string[] =>
  LOOKALIKES.filter(([character]) => code.includes(character)).map(([, words]) => words);
