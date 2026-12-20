import { useTranslation } from 'react-i18next';
import type { FamilyForm, MessageKind, SwitchedOff } from '../lib/family';
import SwitchRow, { Switches } from './ui/SwitchRow';

const KINDS: MessageKind[] = ['notify_missed', 'notify_taken', 'notify_emotion', 'notify_weekly', 'share_summary'];

/** Which messages one family member gets. One that Settings switched off for everybody says so and cannot be changed. */
export default function MessageSwitches({ form, off, onChange }: {
  form: FamilyForm;
  off: SwitchedOff;
  onChange: (form: FamilyForm) => void;
}) {
  const { t, i18n } = useTranslation();
  return (
    <Switches>
      {KINDS.map(kind => (
        <SwitchRow key={kind} title={t(`family.kind.${kind}.title`)}
          help={off[kind] ? t('family.offForAll') : i18n.exists(`family.kind.${kind}.help`) ? t(`family.kind.${kind}.help`) : ''}
          checked={form[kind]} disabled={off[kind]} onChange={value => onChange({ ...form, [kind]: value })} />
      ))}
    </Switches>
  );
}
