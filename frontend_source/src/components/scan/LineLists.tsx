import { useTranslation } from 'react-i18next';
import type { LineDraftRow } from '../../lib/line-drafts';
import { clockTime } from '../../lib/scan-words';
import Button from '../ui/Button';
import Card, { Panel } from '../ui/Card';
import Icon from '../ui/Icon';

/** Medicine photos sent on LINE, read and waiting to be checked. */
export default function LineLists({ rows, disabled, onOpen }: { rows: LineDraftRow[]; disabled: boolean; onOpen: (id: string) => void }) {
  const { t } = useTranslation();
  if (rows.length === 0) return null;
  return (
    <Card aria-labelledby="line-lists">
      <h2 id="line-lists" className="flex items-center gap-gutter-sm font-title text-title-lg text-on-surface">
        <Icon name="chat" className="text-tertiary" />{t('scan.lineTitle')}
      </h2>
      {rows.map((row) => (
        <Panel key={row.id}>
          <p className="font-title text-title-md tabular-nums text-on-surface">{t('scan.lineRow', { count: row.count, time: clockTime(row.created_at) })}</p>
          <Button onClick={() => onOpen(row.id)} disabled={disabled} className="mt-gutter-xs self-start">{t('scan.openLine')}</Button>
        </Panel>
      ))}
    </Card>
  );
}
