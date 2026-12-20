import { Fragment } from 'react';

/** A medicine's name in large letters: a long one such as Amoxicillin/Clavulanate breaks after its stroke, not in a word. */
export default function MedicineName({ name }: { name: string }) {
  const parts = name.trim().split('/');
  return (
    <span className="[overflow-wrap:anywhere] [word-break:keep-all]">
      {parts.map((part, index) => (
        <Fragment key={index}>{part}{index < parts.length - 1 && <>/<wbr /></>}</Fragment>
      ))}
    </span>
  );
}
