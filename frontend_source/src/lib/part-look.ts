import type { IconName } from '../components/ui/icons';
import type { DayPart } from './day-plan';

/** The drawing of each part of the day, beside its name. */
export const PART_ICON: Record<DayPart, IconName> = {
  dawn: 'bedtime', morning: 'wb_sunny', noon: 'light_mode', afternoon: 'partly_cloudy_day', evening: 'wb_twilight', bedtime: 'bedtime',
};
