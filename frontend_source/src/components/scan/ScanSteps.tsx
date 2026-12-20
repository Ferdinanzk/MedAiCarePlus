import { useTranslation } from 'react-i18next';
import { Steps } from '../ui/Steps';

const STEPS = ['photo', 'check', 'save'] as const;
export type ScanStep = (typeof STEPS)[number];

/** Where the patient is: photo, check, save. `finished`: the last step is done too. */
export default function ScanSteps({ step, finished = false }: { step: ScanStep; finished?: boolean }) {
  const { t } = useTranslation();
  return (
    <Steps label={t('scan.steps.label')} now={STEPS.indexOf(step)}
      steps={STEPS.map((name) => ({ label: t(`scan.steps.${name === 'save' && finished ? 'saved' : name}`) }))} />
  );
}
