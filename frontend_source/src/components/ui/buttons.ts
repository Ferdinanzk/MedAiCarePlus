/** How every button of the web app looks; components/ui/Button.tsx is the button itself. One `filled` per screen. With
 *  very large text the words wrap inside: the round ends stop growing at 32 px so that nothing is cut. */
const PILL = 'inline-flex min-w-0 items-center justify-center gap-gutter-sm rounded-[32px] px-gutter-lg text-center font-label text-label-lg '
  + 'transition duration-100 active:scale-[0.98] disabled:active:scale-100 ';
const OFF = 'disabled:bg-surface-container-highest disabled:text-on-surface-variant disabled:shadow-none ';
const SMALL = 'inline-flex min-h-[48px] min-w-0 items-center justify-center gap-gutter-xs rounded-lg border px-gutter-sm py-gutter-xs text-center '
  + 'font-label text-label-md transition duration-100 active:scale-[0.98] disabled:opacity-60 ';

export const LOOKS = {
  /** The one thing to do on this screen. */
  filled: `${PILL}${OFF}min-h-[56px] py-gutter-md bg-primary text-on-primary shadow-md hover:bg-primary-container`,
  /** The one that records a medicine: the same, the tallest of all. */
  dose: `${PILL}${OFF}min-h-[60px] w-full py-gutter-md bg-primary text-on-primary shadow-md hover:bg-primary-container [&_svg]:text-headline-md`,
  /** The main thing of a page whose filled button belongs to something else (Add a medicine). */
  strong: `${PILL}${OFF}min-h-[56px] py-gutter-md border-2 border-primary bg-surface-container-lowest text-primary shadow-sm hover:bg-surface-container-low`,
  /** The other answer, the way back, anything beside the filled one. */
  outlined: `${PILL}${OFF}min-h-[48px] py-gutter-sm border border-outline-variant bg-surface-container-lowest text-primary hover:bg-surface-container-low`,
  /** The same for something that ends or removes (log out, stop, delete): it asks first, in a ConfirmWindow. */
  leave: `${PILL}${OFF}min-h-[48px] py-gutter-sm border border-outline-variant bg-surface-container-lowest text-secondary hover:bg-surface-container-low`,
  /** Only in a ConfirmWindow: yes, remove it. */
  danger: `${PILL}${OFF}min-h-[48px] py-gutter-sm bg-error text-on-error hover:bg-on-error-container`,
  /** Several small ones side by side on a card: refill, change, stop. */
  small: `${SMALL}border-outline-variant/60 bg-surface-container-low text-on-surface hover:bg-surface-container-high`,
  /** The one of them that is wanted now: refill, while the medicine runs low (a Badge says so in words). */
  smallNow: `${SMALL}border-tertiary/30 bg-tertiary-container text-on-tertiary-container hover:bg-tertiary-container/80`,
  /** The way back in the top bar (Frame.tsx). */
  back: 'inline-flex min-h-[48px] min-w-0 items-center justify-center gap-gutter-xs rounded-[32px] border border-outline-variant bg-surface-container-lowest '
    + 'px-gutter-md py-gutter-sm font-label text-label-md text-primary transition duration-100 hover:bg-surface-container-low active:scale-[0.98] [&_svg]:text-title-md',
  /** The same on top of the rail (Menu.tsx): the arrow above the word, in a place that never changes its height. */
  backOver: 'inline-flex h-[56px] w-full min-w-0 flex-col items-center justify-center gap-[2px] rounded-md border border-outline-variant bg-surface-container-lowest '
    + 'text-center font-label text-[min(1.125rem,20px)] font-semibold leading-tight text-primary transition duration-100 hover:bg-surface-container-low active:scale-[0.98] [&_svg]:text-[1.25em]',
  /** Words only: a fold, "see all", something rarely needed. */
  link: 'inline-flex min-h-[48px] min-w-0 items-center gap-gutter-xs px-gutter-sm text-left font-label text-label-md text-primary underline-offset-4 hover:underline disabled:opacity-60',
} as const;

export type Look = keyof typeof LOOKS;
