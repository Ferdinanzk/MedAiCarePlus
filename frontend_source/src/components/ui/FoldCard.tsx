import { useId, useState, type ReactNode } from 'react';
import Icon from './Icon';
import type { IconName } from './icons';

/** Something rarely needed behind one big labelled button, with its state in a few words (`help`). Its content (and what
 *  it loads) waits until it is opened; after that, closing only hides it, so nothing typed and no request under way is
 *  forgotten. `fresh` is for content that only reads: it is read again at each opening. With `open` and `onOpen` the page
 *  decides what stands open. */
export default function FoldCard({ icon, title, help, fresh = false, open: given, onOpen, children }: {
  icon: IconName; title: string; help?: string; fresh?: boolean; open?: boolean; onOpen?: (open: boolean) => void; children: ReactNode;
}) {
  const [own, setOwn] = useState(false);
  const open = given ?? own;
  const [opened, setOpened] = useState(open);
  if (open && !opened) setOpened(true);
  const id = useId();
  return (
    <section aria-labelledby={`${id}-title`} className="rounded-xl border border-outline-variant/50 bg-surface-container-lowest px-gutter-md shadow-sm">
      <h2 id={`${id}-title`}>
        <button type="button" onClick={() => (onOpen ?? setOwn)(!open)} aria-expanded={open} aria-controls={id}
          className="flex min-h-[64px] w-full items-center gap-gutter-sm py-gutter-sm text-left font-title text-title-md text-on-surface">
          <Icon name={icon} className="text-headline-md text-primary" />
          <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
            {title}
            {help && <span className="block font-body text-body-md text-on-surface-variant">{help}</span>}
          </span>
          <Icon name="expand_more" className={`text-headline-md text-primary transition-transform ${open ? 'rotate-180' : ''}`} />
        </button>
      </h2>
      {(fresh ? open : opened) && <div id={id} hidden={!open} className="pb-gutter-md pt-gutter-xs">{children}</div>}
    </section>
  );
}

/** The same for a few more facts inside a card: words only, and what they open under them. Facts are read again at each
 *  opening, so nothing in it may keep something of its own: a form or a button that sends belongs in a FoldCard, or its
 *  state in the page. */
export function Fold({ title, place = '', children }: { title: string; place?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return (
    <div className={place}>
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-controls={id}
        className="-ml-gutter-sm inline-flex min-h-[48px] items-center gap-gutter-xs px-gutter-sm text-left font-label text-label-md text-primary underline-offset-4 hover:underline">
        {title}<Icon name="expand_more" className={`text-title-md transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && <div id={id} className="pb-gutter-xs">{children}</div>}
    </div>
  );
}
