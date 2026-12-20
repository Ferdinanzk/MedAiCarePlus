import type { TFunction } from 'i18next';
import type { MemoryFact, MemoryGroup } from './memory-api';

/** A person or a topic of the memory picture, with its notes, the newest first. */
export interface Remembered extends Omit<MemoryGroup, 'notes'> { id: string; notes: MemoryFact[] }

export const factKey = (kind: string, subject: string) => `${kind}:${subject}`;
export const saidAt = (fact: MemoryFact) => fact.last_said_at ?? fact.learned_at;

/** What the picture shows. Who a note is about comes from the server (memory_people); here its notes are looked up and
 *  the people put in order: the one with the most notes first, then the one spoken about last. */
export function remembered(groups: MemoryGroup[], items: MemoryFact[]) {
  const facts = new Map(items.map(fact => [factKey(fact.kind, fact.subject), fact]));
  const newest = (group: Remembered) => Date.parse(saidAt(group.notes[0]));
  const all = groups.map(group => ({
    ...group,
    id: [group.kind, group.relation, group.name].join(':'),
    notes: group.notes.flatMap(([kind, subject]) => facts.get(factKey(kind, subject)) ?? [])
      .sort((a, b) => Date.parse(saidAt(b)) - Date.parse(saidAt(a))),
  })).filter(group => group.notes.length > 0);
  return {
    people: all.filter(group => group.kind === 'person')
      .sort((a, b) => b.notes.length - a.notes.length || newest(b) - newest(a)),
    topics: all.filter(group => group.kind !== 'person'),
  };
}

const PLACES = 5;

/** The people around me at one time: all of them when there is room, else 4 and a button for the next 4. */
export function around(people: Remembered[], page: number) {
  if (people.length <= PLACES) return { shown: people, more: 0, turned: false };
  const start = page * (PLACES - 1) < people.length ? page * (PLACES - 1) : 0;
  const shown = people.slice(start, start + PLACES - 1);
  return { shown, more: people.length - start - shown.length, turned: start > 0 };
}

const capital = (words: string) => words.charAt(0).toUpperCase() + words.slice(1);

/** The two lines under a person or topic. An English relation may break where it is made of two words (grand-daughter). */
export function lines(group: Remembered, t: TFunction): [string, string] {
  if (group.kind !== 'person') return ['', t(`memory.kind.${group.kind}`)];
  const relation = capital(group.relation).replace(/^(Grand|Step)(?=\w{4})/, '$1\u00ad');
  return group.name ? [relation, capital(group.name)] : ['', relation || t('memory.otherPeople')];
}

/** The same in one line: 孫子小明, 外孫 Christopher, Daughter Elizabeth. */
export const whoIs = (group: Remembered, t: TFunction) =>
  lines(group, t).filter(Boolean).join(' ').replace(/([\u4e00-\u9fff]) (?=[\u4e00-\u9fff])/, '$1');
