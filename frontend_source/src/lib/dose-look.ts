import type { IconName } from '../components/ui/icons';
import type { Tone } from '../components/ui/tones';
import type { DayPart, DoseState } from './day-plan';

/** The one drawing and tone of each state of a dose, wherever it is shown; the words are dose-words.ts's. */
export const DOSE_LOOK: Record<DoseState, { icon: IconName; tone: Tone }> = {
  due: { icon: 'schedule', tone: 'look' },
  awaiting: { icon: 'help', tone: 'look' },
  blocked: { icon: 'back_hand', tone: 'look' },
  empty: { icon: 'inventory_2', tone: 'look' },
  missed: { icon: 'close', tone: 'look' },
  later: { icon: 'schedule', tone: 'info' },
  taken: { icon: 'check_circle', tone: 'fine' },
  skipped: { icon: 'do_not_disturb_on', tone: 'quiet' },
  unrecorded: { icon: 'remove', tone: 'quiet' },
};

/** The same in its part of the day: one that comes before bed has the moon. */
export const doseLook = (state: DoseState, part?: DayPart | null): { icon: IconName; tone: Tone } =>
  (state === 'later' && part === 'bedtime' ? { icon: 'bedtime', tone: 'quiet' } : DOSE_LOOK[state]);
