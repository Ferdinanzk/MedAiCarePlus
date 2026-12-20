import { useId, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

interface SwitchRowProps {
  title: string;
  help?: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (value: boolean) => void;
}

/** A long explanation in two: its first real sentence, and the rest to open. A short one stays whole. */
function split(help: string): [string, string] {
  const chinese = /[一-鿿]/.test(help);
  const sentences = help.match(/[\s\S]*?(?:。|\.(?=\s|$))\s*|[\s\S]+$/g) ?? [help];
  let first = '';
  while (sentences.length && first.length < (chinese ? 10 : 25)) first += sentences.shift();
  const rest = sentences.join('');
  return rest.length > (chinese ? 40 : 110) ? [first, rest] : [help, ''];
}

/** One setting that is on or off: its name and a large switch, the explanation under both. The whole row can be pressed. */
export default function SwitchRow({ title, help = '', checked, disabled, onChange }: SwitchRowProps) {
  const { t } = useTranslation();
  const id = useId();
  const [open, setOpen] = useState(false);
  const [first, rest] = split(help);
  return (
    <label className="block cursor-pointer py-gutter-md">
      <span className="flex flex-wrap items-center justify-end gap-x-gutter-md gap-y-gutter-xs">
        <span id={`${id}-title`} className="min-w-0 flex-[1_1_8rem] font-title text-title-md text-on-surface [overflow-wrap:anywhere]">{title}</span>
        <input type="checkbox" className="switch" aria-labelledby={`${id}-title`} aria-describedby={help ? `${id}-help` : undefined}
          checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />
      </span>
      {help && (
        <span id={`${id}-help`} className="mt-gutter-xs block font-body text-body-md text-on-surface-variant">{first}<span hidden={!open}>{rest}</span></span>
      )}
      {rest && (
        <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} aria-controls={`${id}-help`}
          className="min-h-[48px] font-label text-label-md text-primary underline underline-offset-4">
          {t(open ? 'common.readLess' : 'common.readMore')}
        </button>
      )}
    </label>
  );
}

/** The switches of one card: a line between them, and no extra room above the first and under the last. */
export function Switches({ children }: { children: ReactNode }) {
  return <div className="-my-gutter-md divide-y divide-outline-variant/40">{children}</div>;
}
