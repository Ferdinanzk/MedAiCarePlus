import type { Remembered } from '../lib/memory-groups';
import Icon from './ui/Icon';
import type { IconName } from './ui/icons';
import { TONES } from './ui/tones';

const DRAWINGS = { name: 'person', person: 'person', like: 'favorite', routine: 'wb_sunny', event: 'event_available' } as const satisfies Record<Remembered['kind'], IconName>;

/** The round drawing of a person or topic: the first character of a name (明 for 小明: many names begin with 小 or 阿), a
 *  drawn person when the notes give no name, a drawing for a topic. The name always stands beside or under it. */
export default function MemoryPortrait({ group }: { group: Remembered }) {
  const letter = group.name.replace(/^[小阿](?=.)/, '').charAt(0);
  return (
    <span aria-hidden="true" className={`flex h-16 w-16 shrink-0 items-center justify-center rounded-full border-2 border-surface-container-lowest font-title text-title-lg shadow-sm ${
      TONES[group.kind === 'person' ? 'fine' : 'info']}`}>
      {letter ? <span className="text-headline-md">{letter}</span> : <Icon name={DRAWINGS[group.kind]} className="text-headline-lg" />}
    </span>
  );
}
