import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import type { MemoryFact, MemoryGraphData, MemoryGraphLink, MemoryGraphNode } from '../lib/memory-api';

interface Props { graph: MemoryGraphData | null; items: MemoryFact[] }

const CENTER = { x: 180, y: 180 };
const HUB_RADIUS = 72;
const NOTE_RADIUS = 125;
const HUB_KINDS = new Set(['person_hub', 'group']);
const NOTE_KINDS = new Set(['name', 'person', 'like', 'routine', 'event']);

const localMonthDay = (value?: string | null) => {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return `${date.getMonth() + 1}/${date.getDate()}`;
};

const truncate = (value: string, max = 8) => Array.from(value).length > max
  ? `${Array.from(value).slice(0, max).join('')}…`
  : value;

const factKey = (kind: string, subject: string) => `${kind}:${subject}`;

export default function MemoryGraph({ graph, items }: Props) {
  const { t } = useTranslation();
  const notes = graph?.nodes.filter(node => NOTE_KINDS.has(node.kind)) ?? [];
  const hubs = graph?.nodes.filter(node => HUB_KINDS.has(node.kind)) ?? [];
  const links = graph?.links ?? [];
  const noteFacts = useMemo(() => new Map(items.map(item => [factKey(item.kind, item.subject), item])), [items]);
  const [selectedHub, setSelectedHub] = useState<string | null>(null);
  const [selectedNote, setSelectedNote] = useState<string | null>(null);

  const factForNode = (node: MemoryGraphNode) => node.subject
    ? noteFacts.get(factKey(node.kind, node.subject))
    : undefined;
  const hubForNote = (id: string) => links.find(link => link.type === 'about' && link.target === id)?.source ?? null;
  const activeHub = selectedHub && hubs.some(hub => hub.id === selectedHub)
    ? selectedHub
    : hubs[0]?.id ?? null;
  const selectedNotes = notes.filter(note => hubForNote(note.id) === activeHub && factForNode(note));
  const empty = !graph || notes.length === 0;

  const positions = useMemo(() => {
    const result = new Map<string, { x: number; y: number }>([['me', CENTER]]);
    hubs.forEach((hub, index) => {
      const angle = -Math.PI / 2 + (2 * Math.PI * index) / Math.max(hubs.length, 1);
      result.set(hub.id, {
        x: CENTER.x + Math.cos(angle) * HUB_RADIUS,
        y: CENTER.y + Math.sin(angle) * HUB_RADIUS,
      });
    });
    const grouped = new Map<string, MemoryGraphNode[]>();
    for (const note of notes) {
      const hubId = hubForNote(note.id) ?? 'me';
      grouped.set(hubId, [...(grouped.get(hubId) ?? []), note]);
    }
    let ungroupedIndex = 0;
    for (const [hubId, hubNotes] of grouped) {
      const center = positionsFor(hubId, result);
      const baseAngle = Math.atan2(center.y - CENTER.y, center.x - CENTER.x);
      hubNotes.forEach((note, index) => {
        const spread = Math.min(Math.PI * 0.85, Math.max(0.48, hubNotes.length * 0.26));
        const angle = baseAngle + (hubNotes.length === 1 ? 0 : -spread / 2 + (spread * index) / (hubNotes.length - 1));
        if (hubId === 'me') {
          const soloAngle = -Math.PI / 2 + (2 * Math.PI * ungroupedIndex++) / Math.max(notes.length, 1);
          result.set(note.id, { x: CENTER.x + Math.cos(soloAngle) * NOTE_RADIUS, y: CENTER.y + Math.sin(soloAngle) * NOTE_RADIUS });
        } else {
          result.set(note.id, { x: CENTER.x + Math.cos(angle) * NOTE_RADIUS, y: CENTER.y + Math.sin(angle) * NOTE_RADIUS });
        }
      });
    }
    return result;
  // Graph data is a response snapshot; positions only depend on these arrays.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [graph]);

  function positionsFor(id: string, known: Map<string, { x: number; y: number }>) {
    return known.get(id) ?? CENTER;
  }

  const chooseHub = (id: string) => { setSelectedHub(id); setSelectedNote(null); };
  const chooseNote = (id: string) => { setSelectedHub(hubForNote(id)); setSelectedNote(id); };
  const edgeIsActive = (link: MemoryGraphLink) => Boolean(
    (activeHub && (link.source === activeHub || link.target === activeHub))
    || (selectedNote && (link.source === selectedNote || link.target === selectedNote)),
  );

  if (empty) return <p className="text-base text-gray-600 dark:text-gray-300">{t('memory.graphEmpty')}</p>;

  return (
    <div className="space-y-3 text-gray-900 dark:text-gray-100">
      <svg
        viewBox="0 0 360 360"
        className="block w-full max-w-[420px] mx-auto rounded-xl bg-gray-50 dark:bg-gray-800 text-gray-900 dark:text-gray-100"
        role="img"
        aria-label={t('memory.graphDescription', { count: notes.length })}
      >
        {links.map((link, index) => {
          const from = positions.get(link.source);
          const to = positions.get(link.target);
          if (!from || !to) return null;
          const active = edgeIsActive(link);
          const dashed = link.type === 'mentions' || link.type === 'same_chat';
          return <line key={`${link.source}:${link.target}:${link.type}:${index}`} x1={from.x} y1={from.y} x2={to.x} y2={to.y}
            stroke={active ? '#0057B8' : '#9ca3af'} strokeWidth={active ? 3 : 1.5} strokeDasharray={dashed ? '6 5' : undefined} />;
        })}

        <g>
          <circle cx={CENTER.x} cy={CENTER.y} r="25" fill="#0057B8" />
          <text x={CENTER.x} y={CENTER.y + 6} textAnchor="middle" fontSize="18" fontWeight="700" fill="white">{t('memory.graphMe')}</text>
        </g>

        {hubs.map(hub => {
          const point = positions.get(hub.id) ?? CENTER;
          const active = activeHub === hub.id;
          const label = hub.kind === 'group'
            ? t(hub.id === 'group:events' ? 'memory.graphEvents' : 'memory.graphLikes')
            : hub.label || hub.subject || t('memory.kind.person');
          return (
            <g key={hub.id} role="button" tabIndex={0} aria-label={label} aria-pressed={active}
              onClick={() => chooseHub(hub.id)} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') chooseHub(hub.id); }}
              className="cursor-pointer outline-none">
              <circle cx={point.x} cy={point.y} r="25" fill={active ? '#0057B8' : '#dbeafe'} stroke="#0057B8" strokeWidth="2" />
              <text x={point.x} y={point.y + 6} textAnchor="middle" fontSize="18" fontWeight="700" fill={active ? 'white' : '#003D82'}>{truncate(label, 4)}</text>
            </g>
          );
        })}

        {notes.map(note => {
          const point = positions.get(note.id) ?? CENTER;
          const active = selectedNote === note.id;
          const text = note.label ?? factForNode(note)?.text ?? note.subject ?? '';
          const side = point.x < CENTER.x ? -1 : 1;
          return (
            <g key={note.id} role="button" tabIndex={0} aria-label={text} aria-pressed={active}
              onClick={() => chooseNote(note.id)} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') chooseNote(note.id); }}
              className="cursor-pointer outline-none">
              <circle cx={point.x} cy={point.y} r="25" fill={active ? '#0057B8' : '#ffffff'} stroke={active ? '#0057B8' : '#6b7280'} strokeWidth="2" />
              <text x={point.x - side * 30} y={point.y + 6} textAnchor={side < 0 ? 'start' : 'end'} fontSize="18" fill={active ? '#0057B8' : 'currentColor'}>
                {truncate(text)}
              </text>
            </g>
          );
        })}
      </svg>

      <div className="flex flex-wrap gap-2" role="group" aria-label={t('memory.graphChooseHub')}>
        {hubs.map(hub => {
          const label = hub.kind === 'group'
            ? t(hub.id === 'group:events' ? 'memory.graphEvents' : 'memory.graphLikes')
            : hub.label || hub.subject || t('memory.kind.person');
          return <button key={hub.id} type="button" onClick={() => chooseHub(hub.id)} aria-pressed={activeHub === hub.id}
            className={`min-h-12 rounded-lg border px-3 py-2 text-base ${activeHub === hub.id ? 'border-[#0057B8] bg-blue-50 dark:bg-blue-950 text-[#0057B8] dark:text-blue-200' : 'border-gray-300 dark:border-gray-600 text-gray-800 dark:text-gray-100'}`}>
            {label}
          </button>;
        })}
      </div>

      <div aria-live="polite" className="space-y-2">
        <h4 className="text-base font-semibold">{activeHub ? (hubs.find(hub => hub.id === activeHub)?.label
          || (hubs.find(hub => hub.id === activeHub)?.kind === 'group'
            ? t(activeHub === 'group:events' ? 'memory.graphEvents' : 'memory.graphLikes')
            : hubs.find(hub => hub.id === activeHub)?.subject)
          || t('memory.graphNotes')) : t('memory.graphNotes')}</h4>
        {selectedNotes.length === 0 ? <p className="text-base text-gray-600 dark:text-gray-300">{t('memory.graphNoNotes')}</p> : (
          <ul className="space-y-2">
            {selectedNotes.map(note => {
              const fact = factForNode(note);
              if (!fact) return null;
              return <li key={note.id}>
                <button type="button" onClick={() => chooseNote(note.id)} aria-pressed={selectedNote === note.id}
                  className={`min-h-12 w-full rounded-xl border p-3 text-left text-base ${selectedNote === note.id ? 'border-[#0057B8] bg-blue-50 dark:bg-blue-950' : 'border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-900'}`}>
                  <span className="block break-words">{fact.text}</span>
                  {(fact.last_said_at || note.last_said_at) && <span className="block mt-1 text-base text-gray-600 dark:text-gray-300">
                    {t('memory.saidOn', { date: localMonthDay(fact.last_said_at ?? note.last_said_at) })}
                  </span>}
                </button>
              </li>;
            })}
          </ul>
        )}
      </div>
    </div>
  );
}
