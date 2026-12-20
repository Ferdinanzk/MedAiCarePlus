/** What a state's colour says, for Badge, Disc, Row and Tile; its words and its drawing always say it too. */
export const TONES = {
  /** Taken, connected, done. */
  fine: 'bg-surface-variant text-primary',
  /** Needs the person now, or went wrong: not taken yet, missed, running out. */
  look: 'bg-secondary-container text-on-secondary-container',
  /** Good to know: later today, news, a second kind of tile. */
  info: 'bg-tertiary-container text-on-tertiary-container',
  /** Nothing to do with it: skipped, not recorded, offline. */
  quiet: 'bg-surface-container text-on-surface-variant',
  /** Finished, large: a day with everything taken. */
  full: 'bg-primary text-on-primary',
} as const;

export type Tone = keyof typeof TONES;
