import Icon from './Icon';
import type { IconName } from './icons';

// Beside each other, and one under the other when the text is set so large that the words no longer fit. Four stand two
// by two on a phone.
const THREE = 'grid gap-gutter-sm [grid-template-columns:repeat(auto-fit,minmax(min(100%,6.25rem),1fr))]';
const HALVES = 'grid gap-gutter-sm [grid-template-columns:repeat(auto-fit,minmax(min(100%,max(8.25rem,calc(50%_-_4px))),1fr))]';
const BOX = 'flex min-h-[48px] min-w-0 items-center justify-center gap-gutter-xs border px-gutter-sm py-gutter-xs text-center font-label';
const ON = 'border-primary bg-primary text-on-primary';
const OFF = 'border-outline-variant/60 bg-surface-container-low text-on-surface-variant';

/** Where the person is in a task of a few steps. It only shows; the page's own buttons go on and back. */
export function Steps({ label, steps, now }: { label: string; steps: { label: string; icon?: IconName }[]; now: number }) {
  return (
    <ol aria-label={label} className={steps.length > 3 ? `${HALVES} md:grid-cols-4` : THREE}>
      {steps.map((step, index) => (
        <li key={step.label} aria-current={index === now ? 'step' : undefined}
          className={`${BOX} rounded-md text-label-md ${index === now ? ON : OFF}`}>
          {step.icon && <Icon name={step.icon} className="text-title-md" />}
          <span className="min-w-0 [overflow-wrap:anywhere]">{index + 1}. {step.label}</span>
        </li>
      ))}
    </ol>
  );
}

/** One of a few views of the same page: `pill` for its two halves (chats, what 小慈 remembers), else a filter. `white`
 *  stands in a grey card. */
export function Choices<T extends string>({ label, options, value, onChange, pill = false, white = false }: {
  label: string; options: { value: T; label: string; icon?: IconName }[]; value: T; onChange: (value: T) => void; pill?: boolean;
  white?: boolean;
}) {
  return (
    <div role="group" aria-label={label} className={!pill ? THREE : white ? HALVES : `${HALVES} max-w-md`}>
      {options.map((option) => (
        <button key={option.value} type="button" aria-pressed={option.value === value} onClick={() => onChange(option.value)}
          className={`${BOX} transition-colors duration-100 ${pill ? 'min-h-[52px] rounded-[32px] text-label-lg' : 'rounded-md text-label-md'} ${
            option.value === value ? ON : white ? 'border-outline-variant bg-surface-container-lowest text-on-surface-variant hover:bg-surface-container-low'
              : `${OFF} hover:bg-surface-container-high`}`}>
          {option.icon && <Icon name={option.icon} className="text-title-md" />}
          <span className="min-w-0 [overflow-wrap:anywhere]">{option.label}</span>
        </button>
      ))}
    </div>
  );
}
