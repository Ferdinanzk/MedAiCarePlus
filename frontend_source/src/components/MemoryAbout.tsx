import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { eventDay, noteDay } from '../lib/memory-api';
import { factKey, saidAt, whoIs, type Remembered } from '../lib/memory-groups';
import MemoryPortrait from './MemoryPortrait';
import Button from './ui/Button';
import Card, { Panel } from './ui/Card';

const FEW = 5;

/** What 小慈 remembers about one person or topic: whole sentences, the newest first, each with the day it was said. */
export default function MemoryAbout({ group, people, onSelect, onBack, onChange }: {
  group: Remembered;
  people: Remembered[];
  onSelect: (id: string) => void;
  onBack: () => void;
  onChange: () => void;
}) {
  const { t } = useTranslation();
  const [all, setAll] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const title = useRef<HTMLHeadingElement>(null);

  useEffect(() => {   // it takes the picture's place: read from its top
    title.current?.focus({ preventScroll: true });
    box.current?.scrollIntoView({ block: 'nearest' });
  }, []);

  return (
    <div ref={box} className="flex min-w-0 flex-col items-start gap-gutter-sm">
      <Button icon="arrow_back" onClick={onBack} className="lg:hidden">{t('memory.back')}</Button>
      <Card as="div" soft raised className="w-full">
        <div className="flex flex-wrap items-center gap-gutter-sm border-b border-outline-variant/40 pb-gutter-sm">
          <MemoryPortrait group={group} />
          <div className="min-w-0 flex-[1_1_9rem]">
            <h2 ref={title} tabIndex={-1} className="font-title text-title-lg text-on-surface outline-none [overflow-wrap:anywhere]">{whoIs(group, t)}</h2>
            <p className="font-label text-label-sm text-on-surface-variant">{t('memory.things', { count: group.notes.length })}</p>
          </div>
        </div>
        <ul className="flex flex-col gap-gutter-sm">
          {(all ? group.notes : group.notes.slice(0, FEW)).map(fact => (
            <li key={factKey(fact.kind, fact.subject)}>
              <Panel white>
                <p className="font-body text-body-lg text-on-surface [overflow-wrap:anywhere]">{fact.text}</p>
                <p className="font-label text-label-sm text-on-surface-variant">
                  {fact.event_date && `${t('memory.eventOn', { date: eventDay(fact.event_date) })} · `}
                  {t('memory.saidOn', { date: noteDay(saidAt(fact)) })}
                </p>
                {people.filter(person => person.id !== group.id && person.notes.includes(fact)).map(person => (
                  <Button key={person.id} look="link" end="chevron_right" onClick={() => onSelect(person.id)} className="-mb-gutter-sm -ml-gutter-sm self-start">
                    {t('memory.seeWho', { who: whoIs(person, t) })}
                  </Button>
                ))}
              </Panel>
            </li>
          ))}
        </ul>
        {!all && group.notes.length > FEW && (
          <Button end="expand_more" onClick={() => setAll(true)}>{t('memory.showAll', { count: group.notes.length })}</Button>
        )}
        <Button icon="edit" onClick={onChange}>{t('memory.change')}</Button>
      </Card>
    </div>
  );
}
