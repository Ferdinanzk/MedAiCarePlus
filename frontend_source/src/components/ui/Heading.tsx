import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import Icon from './Icon';

/** The top of a page: its name, beside it one Badge, under it one line. */
export function PageTitle({ badge, help, children }: { badge?: ReactNode; help?: ReactNode; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-gutter-sm">
      <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
        <h1 className="min-w-0 font-headline text-headline-lg text-balance text-on-surface [overflow-wrap:anywhere]">{children}</h1>
        {badge}
      </div>
      {help && <p className="font-body text-body-lg text-pretty text-on-surface-variant">{help}</p>}
    </div>
  );
}

/** A part of a page; `to` and `more` add the way to all of it on the right. */
export function SectionTitle({ id, to, more, children }: { id?: string; to?: string; more?: string; children: ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-gutter-sm">
      <h2 id={id} className="min-w-0 font-title text-title-lg text-on-surface">{children}</h2>
      {to && (
        <Link to={to} className="inline-flex min-h-[48px] items-center gap-gutter-xs px-gutter-sm font-label text-label-md text-primary underline-offset-4 hover:underline">
          {more}<Icon name="chevron_right" className="text-title-md" />
        </Link>
      )}
    </div>
  );
}
