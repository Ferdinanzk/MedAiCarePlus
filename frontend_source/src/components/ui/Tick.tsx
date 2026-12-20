import type { ReactNode } from 'react';

/** A large box to tick, pressed anywhere; with `choice`, one of several of which only one can be chosen. */
export default function Tick({ checked, onChange, choice, children }: {
  checked: boolean; onChange: (on: boolean) => void;
  /** The name the choices of one question share. */
  choice?: string;
  children: ReactNode;
}) {
  return (
    <label className={`flex min-h-[56px] max-w-full grow-[99] basis-32 cursor-pointer items-center gap-gutter-sm rounded-lg border-2 px-gutter-md py-gutter-sm font-label text-label-md ${
      checked ? 'border-primary bg-surface-variant/70 text-primary' : 'border-outline bg-surface-container-lowest text-on-surface'}`}>
      <input type={choice ? 'radio' : 'checkbox'} name={choice} className="h-6 w-6 shrink-0" checked={checked}
        onChange={(event) => onChange(event.target.checked)} />
      <span className="min-w-0 break-words [word-break:keep-all]">{children}</span>
    </label>
  );
}
