import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { autoRecordable, cardProblem, na, timesPerDayOf } from '../../lib/scan';
import type { ActiveMedicine, MedicineDraft, ScanResult } from '../../lib/scan';
import { cannotBeTicked, isRenewal, isSettled, isTyped, isUnanswered, sentBody } from '../../lib/scan-cards';
import { amountGuessed, howRead, MENDED_BY, openQuestion, timesAsRead, timesSuggested, unread, type Question } from '../../lib/scan-questions';
import { amountText, dayText, hoursOf, mealsText, printedText, stockText, timesText } from '../../lib/scan-words';
import { verb } from '../../lib/when-words';
import { useSettled } from '../../hooks/useSettled';
import Badge from '../ui/Badge';
import Button from '../ui/Button';
import Card, { Panel } from '../ui/Card';
import { Fold } from '../ui/FoldCard';
import Icon from '../ui/Icon';
import Notice from '../ui/Notice';
import MedicineFields, { type ChangeMedicine, type Field } from './MedicineFields';
import MedicineQuestion from './MedicineQuestion';
import MedicineName from './MedicineName';
import RenewalBox from './RenewalBox';

/** The lines under the name, in the order a bag gives them. */
type Fact = Exclude<Field, 'name'>;
const FIELDS: Fact[] = ['amount', 'times', 'meals', 'days', 'stock'];

/** Not read, or only assumed: said so, never shown like a value that was read. */
const Unread = ({ children }: { children: ReactNode }) => <Badge tone="look" icon="help">{children}</Badge>;

/** How the medicine was read, beside its name. */
const READ = { all: ['fine', 'check'], amount: ['look', 'warning'], some: ['look', 'help'] } as const;

/**
 * Step 2, one medicine: what was read, then one thing to do. While something was not read that is a question; after the
 * last one it is "the same as on the bag?", or why this medicine cannot be added, or whether to renew.
 */
export default function MedicineCheck({
  draft, index, result, today, start, medicines, refill, added, paperWarning, answered, seen, last,
  onChange, onAnswer, onDecide, onNext, onFillAgain,
}: {
  draft: MedicineDraft; index: number; result: ScanResult; today: string; start: string; medicines: ActiveMedicine[];
  refill?: string; added?: string;
  /** The note printed once for the whole paper: it is not repeated here. */
  paperWarning?: string;
  answered: ReadonlySet<Question>;
  /** The patient went past this medicine before, with what it says now. */
  seen: boolean;
  /** No other medicine waits to be looked at. */
  last: boolean;
  onChange: ChangeMedicine;
  onAnswer: (question: Question) => void;
  /** Ticks or unticks the medicine, then goes on. */
  onDecide: (include: boolean) => void;
  onNext: () => void;
  /** Stops waiting for an answer about a medicine that was sent. False: the list could not be read, so nothing changed. */
  onFillAgain: () => Promise<boolean>;
}) {
  const { t, i18n } = useTranslation();
  // 'list': choosing which line to correct; a field: that line is open.
  const [editing, setEditing] = useState<Field | 'list' | null>(null);
  // A question stays while it is being filled in, though what is typed already settles it.
  const [filling, setFilling] = useState<Question | null>(null);
  const [reading, setReading] = useState(false);
  const [listUnread, setListUnread] = useState(false);
  const cardRef = useRef<HTMLElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const fieldRef = useRef<HTMLDivElement>(null);
  const med = draft.source;
  // Every value below is read from the body the post will send: what the patient confirms is what is stored.
  const sent = sentBody(draft, result);
  const saved = draft.status === 'saved';
  // It was sent and may be stored: nothing of it can be changed until there is an answer.
  const unanswered = isUnanswered(draft);
  const renewal = isRenewal(draft);
  const untickable = cannotBeTicked(draft);
  const tablets = sent.dose_form === 'solid_oral';
  const question = saved || unanswered ? null : filling ?? openQuestion(draft, result, today, answered);
  const settled = useSettled(`${question ?? 'decide'} ${editing ?? ''}`);
  const problem = cardProblem(draft, today);
  const printed = printedText(t, draft);
  const onPhoto = printed && (
    <p className="font-body text-body-md text-on-surface-variant [overflow-wrap:anywhere]">
      <span className="block font-label text-label-sm">{t('scan.onPaper')}</span>{printed}
    </p>
  );
  const read = saved || unanswered || isTyped(draft) ? null : howRead(draft, result, today, answered);
  const missing = new Set(unread(draft, result));
  const day = (iso: string) => dayText(t, iso, i18n.language);
  // Printed as a question until the patient answered it; "not on the bag" is then the patient's own word.
  const open = (key: Question) => missing.has(key) && !answered.has(key) && !saved && !unanswered;
  const unreadMark = <Unread>{t(isTyped(draft) ? 'scan.notFilled' : 'scan.notRead')}</Unread>;

  // The button that was pressed is gone: the next thing is read from here, and the lines to correct are above it.
  const shown = `${question ?? ''} ${editing === null}`;
  const shownRef = useRef(shown);
  useEffect(() => {
    if (shownRef.current === shown) return;
    shownRef.current = shown;
    cardRef.current?.focus({ preventScroll: true });
    if (editing === 'list') listRef.current?.scrollIntoView({ block: 'start' });
    else if (editing !== null) fieldRef.current?.scrollIntoView({ block: 'center' });
  }, [shown, editing]);

  const edit = (field: Field | 'list') => { setFilling(null); setEditing(field); };

  const facts: Record<Fact, { value: ReactNode; notes?: (string | false | null)[]; hidden?: boolean }> = {
    amount: {
      // Drops or a cream read without an amount count as one unit each time: it is sent, so it shows, but as a guess.
      value: open('amount') ? unreadMark
        : !tablets && amountGuessed(draft) && !answered.has('amount') && !saved && !unanswered
          ? <Unread>{t('scan.countedAs', { amount: amountText(t, sent) })}</Unread> : amountText(t, sent),
      notes: !tablets ? [t('scan.formIs', { form: t(`medications.doseForms.${sent.dose_form}`) }), t('scan.useAsPrinted')] : [],
    },
    times: {
      value: (() => {
        const times = timesText(t, sent);
        if (sent.prescription_meta.as_needed) {
          const most = sent.max_daily_doses ? t('when.neededMax', { count: sent.max_daily_doses, ...verb(sent.dose_form) }) : t('when.needed', verb(sent.dose_form));
          return <>{open('most') ? <>{most} <Unread>{t('scan.maxNotRead')}</Unread></> : most}{times && <span className="block">{times}</span>}</>;
        }
        if (times) return <>{t('scan.timesCount', { count: timesPerDayOf(draft) })}<span className="block">{times}</span></>;
        if (renewal) return t('scan.asBefore');
        return open('times') ? unreadMark : t('when.noTime');
      })(),
      notes: [
        med.schedule_source === 'icons' && timesAsRead(draft) && t('scan.fromIcons'),
        timesSuggested(draft) && t('scan.timesSuggested'),
        !draft.asNeeded && (med.interval_hours ?? 0) > 24 && question !== 'times'
          && t('scan.everyFewDays', { days: Math.round((med.interval_hours ?? 48) / 24) }),
        // The overdose limits the paper states are stored too.
        !draft.asNeeded && !!sent.max_daily_doses && t('medications.limitDaily', { count: sent.max_daily_doses }),
        !!sent.min_interval_minutes && t('medications.limitGap', { hours: hoursOf(sent.min_interval_minutes) }),
      ],
    },
    meals: {
      value: mealsText(t, sent) || (open('meals') ? unreadMark : t('scan.noMeals')),
      // Drops and creams have nothing to do with meals; a plain renewal has no mark because the medicine has none, and a
      // renewal without dose times keeps the stored marks with the stored times.
      hidden: (renewal && timesPerDayOf(draft) === 0) || (mealsText(t, sent) === '' && !missing.has('meals')),
    },
    days: {
      value: renewal ? (draft.days.trim() ? t('scan.daysCount', { count: Number(draft.days) }) : unreadMark)
        : open('start') && sent.use_before ? <Unread>{t('scan.assumed')}<span className="block">{day(sent.use_before)}</span></Unread>
          : open('days') ? unreadMark
            : sent.use_before ? day(sent.use_before) : t('scan.noEndShort'),
      // A card that cannot be added gets no reminders, and neither does a medicine without dose times.
      notes: [!renewal && !untickable && !open('days') && !open('start') && timesPerDayOf(draft) > 0
        && (sent.use_before ? t('scan.remindersUntil') : t('scan.noLastDay'))],
      // Shown with the renewal's other figures, old and new.
      hidden: renewal,
    },
    stock: {
      value: draft.stock.trim() === '' ? unreadMark : stockText(t, sent),
      hidden: renewal && !!draft.renewal,
    },
  };

  const fieldBox = (field: Field) => (
    <div ref={fieldRef} className="flex flex-col gap-gutter-md rounded-lg border-2 border-primary/60 bg-surface-container-lowest p-gutter-md">
      <MedicineFields field={field} draft={draft} start={start} change={onChange} />
      {problem && (MENDED_BY[problem] === 'most' ? 'times' : MENDED_BY[problem]) === field && (
        <Notice icon="error" tone="error">{t(`scan.problems.${problem}`)}</Notice>
      )}
    </div>
  );
  /** A line to correct: its name, what it says now, and the pencil. */
  const line = (field: Field, label: string, value: ReactNode) => (editing === field
    ? <div key={field}>{fieldBox(field)}</div>
    : (
      <button key={field} type="button" onClick={() => setEditing(field)}
        className="flex min-h-[64px] w-full flex-col justify-center rounded-lg border border-outline-variant bg-surface-container-lowest px-gutter-md py-gutter-sm text-left transition-colors duration-100 hover:bg-surface-container-high">
        {/* The pencil beside the label: a clock time keeps the whole width in very large text. */}
        <span className="flex w-full items-center justify-between gap-gutter-sm font-label text-label-sm text-on-surface-variant">
          {label}<Icon name="edit" className="text-title-lg text-primary" />
        </span>
        <span className="font-label text-label-lg text-on-surface [overflow-wrap:anywhere] [word-break:keep-all]">{value}</span>
      </button>
    ));

  const press = (label: string, action: () => void, look: 'filled' | 'outlined' | 'link') => (
    <Button look={look} asleep={!settled} onClick={action} className={look === 'link' ? 'self-center' : 'min-h-[56px] w-full'}>{label}</Button>
  );
  const fillAgain = async () => {
    setListUnread(false);
    setReading(true);
    setListUnread(!await onFillAgain());
    setReading(false);
  };
  const onward = t(last ? 'scan.decide.understood' : 'scan.decide.understoodNext');
  const block = draft.kind === 'repeated' ? 'scan.kindRepeated'
    : draft.kind === 'same_bag' ? 'scan.kindSameBag'
      : draft.block === 'expired' ? 'scan.blockExpired'
        : draft.block === 'ended' ? (renewal ? 'scan.blockEndedRenew' : 'scan.blockEnded') : null;

  return (
    <section id={`scan-card-${index}`} ref={cardRef} tabIndex={-1} className="flex flex-col gap-gutter-md outline-none">
      {editing === null ? (
        // The one in hand has the green edge: the medicine, or the question about it.
        <Card as="div" soft edge={question || saved ? 'none' : 'now'}>
          <div className="flex flex-col gap-gutter-xs">
            <div className="flex flex-wrap items-start justify-between gap-gutter-sm">
              <h3 className="min-w-0 flex-[1_1_10rem] font-headline text-headline-md text-on-surface">
                {draft.name.trim() ? <MedicineName name={draft.name} /> : (isTyped(draft) ? t('scan.newMedicine') : <Unread>{t('scan.nameNotRead')}</Unread>)}
              </h3>
              {read && <Badge tone={READ[read][0]} icon={READ[read][1]} small>{t(`scan.read.${read}`)}</Badge>}
            </div>
            {/* Always, also when the name seems to hold it: a name with 25mg and a strength of 5mg must be seen. */}
            {sent.dosage && <p className="font-body text-body-lg text-on-surface"><MedicineName name={t('scan.strengthIs', { text: sent.dosage })} /></p>}
          </div>
          {onPhoto}
          <Panel white>
            <dl className="divide-y divide-outline-variant/40">
              {FIELDS.filter((field) => !facts[field].hidden).map((field) => {
                const { value, notes } = facts[field];
                return (
                  <div key={field} className="flex flex-wrap items-baseline gap-x-gutter-md gap-y-gutter-xs py-gutter-sm">
                    <dt className="grow-0 basis-20 font-label text-label-md text-on-surface-variant">{t(`scan.facts.${field}`)}</dt>
                    <dd className="min-w-0 flex-1 basis-40 font-label text-label-lg tabular-nums text-on-surface [overflow-wrap:anywhere] [word-break:keep-all]">
                      {value}
                      {notes?.filter(Boolean).map((text) => <span key={String(text)} className="block font-body text-body-md text-on-surface-variant [word-break:normal]">{text}</span>)}
                    </dd>
                  </div>
                );
              })}
            </dl>
          </Panel>
          {!autoRecordable(draft) && <Notice icon="info">{t('medications.reachyConfirmHint')}</Notice>}
          {na(med.warning) && med.warning !== paperWarning && <Notice icon="description" title={t('scan.paperNote')}>{med.warning}</Notice>}
          {(na(med.pill_description) || na(med.clinical_uses)) && (
            <Fold place="-my-gutter-sm" title={t('medications.more')}>
              <div className="flex flex-col gap-gutter-xs font-body text-body-md text-on-surface [overflow-wrap:anywhere]">
                {na(med.pill_description) && <p>{t('scan.appearance')}: {med.pill_description}</p>}
                {na(med.clinical_uses) && <p>{t('scan.clinicalUses')}: {med.clinical_uses}</p>}
              </div>
            </Fold>
          )}
        </Card>
      ) : (
        <Card as="div" soft edge="now">
          <div ref={listRef} className="flex flex-col gap-gutter-sm">
            <div>
              <h3 className="font-headline text-headline-md text-on-surface">{t('scan.edit.title')}</h3>
              <p className="font-body text-body-md text-on-surface-variant">{t('scan.edit.help')}</p>
            </div>
            {onPhoto}
            {line('name', t('medications.name'), <>
              {sent.name ? <MedicineName name={sent.name} /> : unreadMark}
              {sent.dosage && <span className="block"><MedicineName name={t('scan.strengthIs', { text: sent.dosage })} /></span>}
            </>)}
            {FIELDS.map((field) => line(field, t(renewal && field === 'days' ? 'scan.days' : `scan.facts.${field}`), facts[field].value))}
          </div>
          <Button look="filled" onClick={() => setEditing(null)} className="w-full">{t('scan.edit.done')}</Button>
        </Card>
      )}

      {editing === null && (
        <>
          {renewal && !saved && (
            <RenewalBox draft={draft} sent={sent} medicines={medicines} refill={refill} added={added}
              onPickAgain={(draft.matchIds?.length ?? 0) > 1 ? () => onChange((d) => ({ ...d, targetId: undefined })) : undefined} />
          )}
          {draft.status === 'failed' && <Notice icon="error" tone="error">{t(draft.errorKey ?? 'scan.saveOneFailed', { button: t('common.save') })}</Notice>}
          {/* A renewal refused as the same bag is settled; once the sort makes it a same-bag card, its own text says it. */}
          {isSettled(draft) && draft.kind !== 'same_bag' && <Notice icon="error" tone="error">{t('scan.renewSameBag')}</Notice>}

          {saved ? <Notice icon="check_circle" tone="fine" title={t('scan.saved')} /> : unanswered ? (
            <>
              {listUnread && <Notice role="alert" icon="error" tone="error">{t('scan.listUnread')}</Notice>}
              <Button look="filled" asleep={!settled} disabled={reading} onClick={onNext} className="min-h-[56px] w-full">{onward}</Button>
              <Button look="link" asleep={!settled} busy={reading} onClick={fillAgain} className="self-center">{t('medications.fillAgain')}</Button>
            </>
          ) : question ? (
            <>
              <MedicineQuestion key={question} question={question} draft={draft} today={today} start={start} medicines={medicines}
                change={(change) => { setFilling(question); onChange(change); }}
                done={() => { setFilling(null); onAnswer(question); }} edit={edit} />
              {press(t(renewal ? 'scan.decide.renewNo' : 'scan.decide.leaveOut'), () => onDecide(false), 'link')}
            </>
          ) : block ? (
            <>
              <Notice icon="warning" tone="look"><span className="font-label text-label-md text-on-surface">{t(block)}</span></Notice>
              {press(onward, onNext, 'filled')}
              {press(t('scan.decide.readWrong'), () => edit('list'), 'outlined')}
            </>
          ) : (
            <>
              {seen && draft.status !== 'failed' && !isSettled(draft) && (
                <Notice icon={draft.include ? 'check_circle' : 'do_not_disturb_on'} tone={draft.include ? 'fine' : 'info'}>
                  <span className="font-label text-label-md text-on-surface">{t(`scan.chosen.${renewal ? (draft.include ? 'renew' : 'wait') : draft.include ? 'add' : 'skip'}`)}</span>
                </Notice>
              )}
              <p className="pt-gutter-xs font-headline text-headline-md text-on-surface">
                {t(renewal ? 'scan.decide.renew' : isTyped(draft) ? 'scan.decide.right' : 'scan.decide.same')}
              </p>
              {press(t(renewal ? 'scan.decide.renewYes' : isTyped(draft) ? 'scan.decide.rightYes' : 'scan.decide.sameYes'), () => onDecide(true), 'filled')}
              {press(t(isTyped(draft) ? 'scan.decide.rightChange' : 'scan.decide.change'), () => edit('list'), 'outlined')}
              {press(t(renewal ? 'scan.decide.renewNo' : 'scan.decide.leaveOut'), () => onDecide(false), 'link')}
            </>
          )}
        </>
      )}
    </section>
  );
}
