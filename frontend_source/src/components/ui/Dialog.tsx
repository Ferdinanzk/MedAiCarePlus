import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { DOSE_SETTLE_MS, useSettled } from '../../hooks/useSettled';
import { ANSWER_MS } from '../../lib/api-deadline';
import Button from './Button';
import Icon from './Icon';
import type { IconName } from './icons';
import Notice from './Notice';
import { useBackKey } from './useBackKey';
import type { Question } from './useQuestion';

/** What every window shares: the grey over the page, the keyboard that stays inside, Escape, the phone's back key (`back`),
 *  and the focus that goes back to the button that opened it. */
function Window({ id, described = false, place, light = false, locked = false, back = false, className, onClose, children }: {
  id: string; described?: boolean;
  /** Where it stands on the screen, with its margins. */
  place: string;
  /** Nothing is asked in it: a tap beside it closes it too. */
  light?: boolean;
  /** Something is being done in it: nothing closes it. */
  locked?: boolean;
  /** The phone's back key closes it, and the page under it stays (useBackKey). */
  back?: boolean;
  className: string; onClose: () => void;
  /** With `back` every button that closes it uses `close`, and says what comes after. */
  children: ReactNode | ((close: (after?: () => void) => void) => ReactNode);
}) {
  const box = useRef<HTMLDivElement>(null);
  const close = useBackKey(back, onClose);

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    const first = box.current?.querySelector<HTMLElement>('[data-first]') ?? box.current;
    first?.focus();
    const scroll = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = scroll;
      before?.focus();
    };
  }, []);

  // Its buttons cannot be pressed now: the keyboard waits on the window itself, not on the page under it
  useEffect(() => { if (locked) box.current?.focus(); }, [locked]);

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Escape') {
      event.stopPropagation();
      if (!locked) close();
      return;
    }
    if (event.key !== 'Tab') return;
    const inside = [...box.current!.querySelectorAll<HTMLElement>('a[href], button:not(:disabled), input, select, textarea, [tabindex="0"]')];
    const edge = event.shiftKey ? inside[0] : inside[inside.length - 1];
    if (document.activeElement !== edge && document.activeElement !== box.current) return;
    event.preventDefault();
    (event.shiftKey ? inside[inside.length - 1] : inside[0])?.focus();
  };

  return (
    // A press beside a window that is not `light` does nothing, and leaves the keyboard inside
    <div onMouseDown={(event) => { if (event.target === event.currentTarget) event.preventDefault(); }}
      onClick={(event) => { if (light && event.target === event.currentTarget) close(); }}
      className={`fixed inset-0 z-50 flex justify-center bg-on-surface/50 ${place}`}>
      <div ref={box} role="dialog" aria-modal="true" aria-labelledby={`${id}-title`} aria-describedby={described ? `${id}-body` : undefined}
        tabIndex={-1} onKeyDown={onKeyDown}
        className={`flex max-h-full w-full flex-col bg-surface-container-lowest shadow-lg outline-none ${className}`}>
        {typeof children === 'function' ? children(close) : children}
      </div>
    </div>
  );
}

const TITLE = 'min-w-0 font-headline text-headline-md text-balance text-on-surface [overflow-wrap:anywhere]';

/** A window over the page. Very large text scrolls inside it. On a low screen its buttons stay in sight at its lower edge:
 *  with the keyboard open the way to save would be below it. */
export default function Dialog({ title, icon, warn = false, wide = false, locked = false, onClose, buttons, children }: {
  title: ReactNode; icon?: IconName; warn?: boolean; wide?: boolean;
  /** Something is being done in it: nothing closes it. */
  locked?: boolean;
  onClose: () => void;
  /** The last one is the main one. */
  buttons: ReactNode;
  children?: ReactNode;
}) {
  const id = useId();
  return (
    <Window id={id} described={Boolean(children)} locked={locked} place="items-center p-page-margin low:p-gutter-sm" onClose={onClose}
      className={`gap-gutter-md overflow-y-auto rounded-xl p-gutter-lg low:scroll-pb-[88px] low:pb-0 ${wide ? 'max-w-2xl' : 'max-w-md'}`}>
      <div className="flex items-start gap-gutter-sm">
        {icon && <Icon name={icon} className={`mt-[0.1875rem] text-headline-md ${warn ? 'text-error' : 'text-primary'}`} />}
        <h2 id={`${id}-title`} className={TITLE}>{title}</h2>
      </div>
      {children && <div id={`${id}-body`} className="font-body text-body-lg text-on-surface-variant [overflow-wrap:anywhere]">{children}</div>}
      {/* On a low screen the room below them is theirs, not the window's: the rest would show in it */}
      <div className="flex flex-col gap-gutter-sm pt-gutter-xs sm:flex-row sm:[&>*]:flex-1 low:sticky low:bottom-0 low:-mx-gutter-lg low:bg-surface-container-lowest low:px-gutter-lg low:pb-gutter-md">
        {buttons}
      </div>
    </Window>
  );
}

/** The name of a window and its way out, in sight while the rest scrolls under them. */
function Head({ id, title, help, locked = false, onClose }: { id: string; title: ReactNode; help?: ReactNode; locked?: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  return (
    <div className="flex shrink-0 flex-wrap items-center justify-between gap-x-gutter-sm border-b border-outline-variant/40 px-gutter-lg py-gutter-sm">
      <div className="min-w-0 flex-[1_1_9rem]">
        <h2 id={`${id}-title`} className={TITLE}>{title}</h2>
        {help && <p className="line-clamp-2 [overflow-wrap:anywhere] font-body text-body-md text-on-surface-variant">{help}</p>}
      </div>
      <Button icon="close" disabled={locked} onClick={onClose} className="shrink-0">{t('common.close')}</Button>
    </div>
  );
}

/** A long form in a window: its name and the way out stay in sight, the form scrolls under them. `children` is the <form>
 *  itself (min-h-0 flex-1 overflow-y-auto), with a FormEnd as its last part. */
export function FormWindow({ title, help, locked = false, onClose, children }: {
  title: ReactNode;
  /** What it is about, in one line: the medicine's name. */
  help?: ReactNode;
  /** It is being saved: nothing closes it. */
  locked?: boolean;
  onClose: () => void; children: ReactNode;
}) {
  const id = useId();
  return (
    <Window id={id} locked={locked} place="items-center p-gutter-sm sm:p-page-margin low:p-gutter-sm" onClose={onClose} className="max-w-xl overflow-hidden rounded-xl low:max-w-4xl">
      <Head id={id} title={title} help={help} locked={locked} onClose={onClose} />
      {children}
    </Window>
  );
}

/** A choice that slides in over the bottom of a phone, under the thumb: the menu. Nothing is asked or changed in it, so a
 *  tap beside it and the phone's back key close it too. Very large text scrolls inside it. `children` gets `close`, for a
 *  row that closes it and then does something; a <Link> in it has `replace`, as the sheet's own step in the history goes. */
export function Sheet({ title, onClose, children }: {
  title: ReactNode; onClose: () => void; children: (close: (after?: () => void) => void) => ReactNode;
}) {
  const id = useId();
  return (
    // From a phone's bottom edge; on a tablet or Kebbi's wide, low screen a window in the middle: a sheet that stops
    // half-way up looks cut off there
    <Window id={id} light back place="items-end pt-page-margin lg:items-center lg:p-page-margin" onClose={onClose}
      className="safe-area-bottom max-w-xl overflow-hidden rounded-t-xl lg:rounded-xl">
      {(close) => (
        <>
          <Head id={id} title={title} onClose={() => close()} />
          <div className="min-h-0 flex-1 overflow-y-auto p-gutter-sm">{children(close)}</div>
        </>
      )}
    </Window>
  );
}

/** "Are you sure?" before anything that cannot be taken back. The safe answer has the focus. What is sent while it stands
 *  open goes through a `question` (useQuestion): until the answer comes nothing closes it, and when none comes (no internet)
 *  it says so and can be pressed again or left. `onNo` alone is for a window that goes as soon as "yes" is pressed. */
export function ConfirmWindow({ title, yes, no, danger = false, question, failed, onYes, onNo = question?.leave, children }: {
  title: ReactNode; yes: string; no: string;
  /** It removes something for good. */
  danger?: boolean;
  onYes: () => void; children?: ReactNode;
} & ({
  question: Pick<Question<never>, 'busy' | 'failed' | 'leave'>;
  /** The sentence when it did not work. */
  failed?: string;
  onNo?: undefined;
} | { question?: undefined; failed?: undefined; onNo: () => void })) {
  const { t } = useTranslation();
  const busy = question?.busy ?? false;
  // It can come up under the finger that opened the window: a second tap of a shaking hand answers nothing
  const ready = useSettled('yes', DOSE_SETTLE_MS);
  const [press, setPress] = useState(0);
  /** The press that had no answer in time. */
  const [unanswered, setUnanswered] = useState<number | null>(null);
  useEffect(() => {
    if (!busy) return;
    const timer = window.setTimeout(() => setUnanswered(press), ANSWER_MS);
    return () => window.clearTimeout(timer);
  }, [busy, press]);
  const late = busy && unanswered === press;
  const locked = busy && !late;
  const problem = late ? t('common.noAnswerYet') : question?.failed ? failed : undefined;
  return (
    <Dialog title={title} icon={danger ? 'warning' : undefined} warn={danger} locked={locked} onClose={onNo!} buttons={(
      <>
        {/* Nobody knows whether it was kept: the way out is only called that then */}
        <Button look="outlined" data-first disabled={locked} onClick={onNo}>{late ? t('common.close') : no}</Button>
        <Button look={danger ? 'danger' : 'filled'} busy={locked} asleep={!ready} onClick={() => { setPress(press + 1); onYes(); }}>{yes}</Button>
      </>
    )}>
      {(children || problem) && (
        <>
          {children}
          {problem && <Notice role="alert" icon={late ? 'cloud_off' : 'error'} tone="error" className="mt-gutter-md">{problem}</Notice>}
        </>
      )}
    </Dialog>
  );
}
