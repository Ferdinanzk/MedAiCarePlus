import { useTranslation } from 'react-i18next';
import type { LegalNotice } from '../lib/consent-api';

/** A line of a notice, with its **bold** words. */
export function Bold({ children: text }: { children: string }) {
  return text.split(/(\*\*[\s\S]+?\*\*)/g).map((part, index) =>
    part.startsWith('**') && part.endsWith('**')
      ? <strong key={index} className="text-on-surface">{part.slice(2, -2)}</strong>
      : part,
  );
}

/** A notice of app/legal, word for word and in its own order (what is agreed to is stored with the hash of this text).
 *  `titled`: the page shows its title itself. On a phone each line of a table is a box of its own, with the name of the
 *  column before its text, so nobody has to move it sideways. */
export default function LegalDocument({ document, showChanges = false, titled = false }: { document: LegalNotice; showChanges?: boolean; titled?: boolean }) {
  const { t } = useTranslation();

  return (
    <article lang={document.language} className="flex min-w-0 flex-col gap-gutter-lg font-body text-body-lg text-on-surface-variant [overflow-wrap:anywhere]">
      {!titled && <h2 className="font-headline text-headline-md text-on-surface"><Bold>{document.title}</Bold></h2>}
      {showChanges && document.what_changed.length > 0 && (
        <section className="flex flex-col gap-gutter-xs rounded-lg border border-outline-variant/40 bg-surface-container-lowest p-gutter-md">
          <h3 className="font-title text-title-lg text-on-surface">{t('legal.whatChanged')}</h3>
          <ul className="flex list-disc flex-col gap-gutter-xs pl-gutter-lg">
            {document.what_changed.map((change, index) => <li key={index}><Bold>{change}</Bold></li>)}
          </ul>
        </section>
      )}
      {document.sections.map(section => (
        <section key={section.id} id={section.id} className="flex flex-col gap-gutter-xs">
          <h3 className="font-title text-title-lg text-on-surface"><Bold>{section.heading}</Bold></h3>
          {section.blocks.map((block, index) => {
            if (block.type === 'p') return <p key={index} className="text-pretty"><Bold>{block.text}</Bold></p>;
            if (block.type === 'list') return (
              <ul key={index} className="flex list-disc flex-col gap-gutter-xs pl-gutter-lg">
                {block.items.map((item, itemIndex) => <li key={itemIndex}><Bold>{item}</Bold></li>)}
              </ul>
            );
            return (
              <table key={index} role="table" className="mt-gutter-xs block w-full text-left font-body text-body-md sm:table">
                <thead role="rowgroup" className="sr-only sm:not-sr-only sm:table-header-group">
                  <tr role="row">{block.header.map((heading, column) => (
                    <th key={column} role="columnheader" scope="col" className="p-gutter-sm font-label text-label-md text-on-surface"><Bold>{heading}</Bold></th>
                  ))}</tr>
                </thead>
                <tbody role="rowgroup" className="flex flex-col gap-gutter-sm sm:table-row-group">
                  {block.rows.map((row, rowIndex) => (
                    <tr key={rowIndex} role="row" className="flex flex-col gap-gutter-xs rounded-lg border border-outline-variant/40 bg-surface-container-lowest p-gutter-md sm:table-row sm:rounded-none sm:bg-transparent">
                      {row.map((cell, column) => (
                        <td key={column} role="cell" className="block align-top sm:table-cell sm:border-t sm:border-outline-variant/60 sm:p-gutter-sm">
                          <span aria-hidden="true" className="block font-label text-label-md text-on-surface sm:hidden"><Bold>{block.header[column] ?? ''}</Bold></span>
                          <Bold>{cell}</Bold>
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            );
          })}
        </section>
      ))}
    </article>
  );
}
