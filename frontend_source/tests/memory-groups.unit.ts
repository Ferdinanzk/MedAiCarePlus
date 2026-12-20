import assert from 'node:assert/strict';
import { test } from 'node:test';
import { around, lines, remembered, whoIs, type Remembered } from '../src/lib/memory-groups.ts';
import type { MemoryFact, MemoryGroup, MemoryKind } from '../src/lib/memory-api.ts';

const t = ((key: string) => key) as never;
const fact = (kind: MemoryKind, subject: string, day = 1): MemoryFact => ({
  kind, subject, text: subject, event_date: null, source: 'chat', conversation_ids: [],
  learned_at: `2026-12-${String(day).padStart(2, '0')}T02:00:00Z`,
});
const person = (relation: string, name: string, ...subjects: string[]): MemoryGroup =>
  ({ kind: 'person', relation, name, notes: subjects.map(subject => ['person', subject]) });

test('no notes and no groups give an empty picture', () => {
  assert.deepEqual(remembered([], []), { people: [], topics: [] });
  // a group whose notes were just deleted is gone, not an empty bubble
  assert.deepEqual(remembered([person('孫子', '小明', 'a')], []), { people: [], topics: [] });
});

test('most notes first, then the one spoken about last; the notes of each the newest first', () => {
  const items = [fact('person', 'a1', 3), fact('person', 'b1', 2), fact('person', 'b2', 9), fact('person', 'c1', 8), fact('like', 'tea', 1)];
  const { people, topics } = remembered([person('兒子', '志豪', 'a1'), person('女兒', '淑芬', 'b1', 'b2'), person('孫子', '小明', 'c1'),
    { kind: 'like', relation: '', name: '', notes: [['like', 'tea']] }], items);
  assert.deepEqual(people.map(one => one.name), ['淑芬', '小明', '志豪']);
  assert.deepEqual(people[0].notes.map(note => note.subject), ['b2', 'b1']);
  assert.deepEqual(topics.map(one => one.kind), ['like']);
});

test('five people stand around me; of more, four and the way to the next four, and back', () => {
  const people = (count: number) => Array.from({ length: count }, (_, index) => ({ id: String(index) })) as Remembered[];
  const ids = (count: number, page: number) => around(people(count), page).shown.map(one => one.id);
  assert.deepEqual(around(people(5), 0), { shown: people(5), more: 0, turned: false });
  assert.deepEqual([around(people(6), 0).more, around(people(12), 0).more, around(people(12), 1).more, around(people(12), 2).more], [2, 8, 4, 0]);
  assert.deepEqual([...ids(12, 0), ...ids(12, 1), ...ids(12, 2)], people(12).map(one => one.id));   // nobody is left out
  assert.equal(around(people(12), 2).turned, true);
  assert.deepEqual(ids(6, 5), ids(6, 0));   // people deleted meanwhile: never an empty picture
});

test('relation and name in two lines, and in one', () => {
  const who = (relation: string, name: string) => ({ ...person(relation, name), id: '', notes: [] }) as Remembered;
  assert.deepEqual(lines(who('孫子', '小明'), t), ['孫子', '小明']);
  assert.deepEqual(lines(who('先生', ''), t), ['', '先生']);
  assert.deepEqual(lines(who('', ''), t), ['', 'memory.otherPeople']);
  assert.deepEqual(lines(who('granddaughter', 'Amy'), t), ['Grand\u00addaughter', 'Amy']);
  assert.deepEqual(lines({ ...who('', ''), kind: 'like' }, t), ['', 'memory.kind.like']);
  assert.equal(whoIs(who('孫子', '小明'), t), '孫子小明');
  assert.equal(whoIs(who('外孫', 'Christopher'), t), '外孫 Christopher');
  assert.equal(whoIs(who('daughter', 'Elizabeth'), t), 'Daughter Elizabeth');
});
