import { useId, type InputHTMLAttributes, type ReactNode } from 'react';
import Icon from './Icon';
import { INPUT } from './input';

/** A question of a form: its label above, a line of help, what is wrong with the answer. `children` gets the id and what
 *  describes it, for a select, a textarea or any other control (with the class INPUT). */
export function Field({ label, help, error, children }: {
  label: ReactNode; help?: ReactNode; error?: ReactNode;
  children: (control: { id: string; 'aria-describedby'?: string; 'aria-invalid'?: true }) => ReactNode;
}) {
  const id = useId();
  const described = [help && `${id}-help`, error && `${id}-error`].filter(Boolean).join(' ');
  return (
    <div className="flex flex-col gap-gutter-xs">
      <label htmlFor={id} className="font-label text-label-md text-on-surface">{label}</label>
      {help && <p id={`${id}-help`} className="font-body text-body-md text-on-surface-variant">{help}</p>}
      {children({ id, 'aria-describedby': described || undefined, 'aria-invalid': error ? true : undefined })}
      {error && (
        <p id={`${id}-error`} role="alert" className="flex items-start gap-gutter-xs font-body text-body-md text-error">
          <Icon name="error" className="mt-[0.1875rem] text-title-md" />{error}
        </p>
      )}
    </div>
  );
}

/** A line to type in. */
export function TextField({ label, help, error, ...input }: { label: ReactNode; help?: ReactNode; error?: ReactNode }
  & Omit<InputHTMLAttributes<HTMLInputElement>, 'id' | 'className'>) {
  return <Field label={label} help={help} error={error}>{(control) => <input type="text" {...input} {...control} className={INPUT} />}</Field>;
}
