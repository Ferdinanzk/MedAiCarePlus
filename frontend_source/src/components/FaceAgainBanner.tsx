import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { aiApi } from '../lib/ai-api';
import { faceAgainPutOff, putOffFaceAgain } from '../lib/face-again';
import Button from './ui/Button';
import Card, { Fact } from './ui/Card';
import Row from './ui/Row';

/** Asks for the face photos while 小慈 and face login do not know this account's face and the server says the person
 *  should register it (`ask`: after a change of the face recognition, or with a robot paired). The first page asks in
 *  full (`full`); every other page, and the first one after "Not now", keeps one line. Errors show nothing. */
export default function FaceAgainBanner({ full = false }: { full?: boolean }) {
  const { t } = useTranslation();
  const [ask, setAsk] = useState<'again' | 'first' | null>(null);
  const [putOff, setPutOff] = useState(faceAgainPutOff);

  useEffect(() => {
    let alive = true;
    aiApi.faceStatus().then(face => { if (alive && face.ask) setAsk(face.again ? 'again' : 'first'); }, () => {});
    return () => { alive = false; };
  }, []);

  if (!ask) return null;
  const photos = `/onboarding?face=${ask}`;
  if (!full || putOff) {
    return <Row to={photos} icon="face" tone="look" title={t(`faceEnroll.${ask}Title`)}>{t('faceEnroll.takePhotos')}</Row>;
  }
  return (
    <Card role="alert" soft>
      <div className="flex flex-col gap-gutter-xs">
        <p className="font-title text-title-lg text-on-surface">{t(`faceEnroll.${ask}Title`)}</p>
        <Fact icon="face" look>{t(`faceEnroll.${ask}Body`)}</Fact>
      </div>
      <div className="flex flex-wrap gap-gutter-sm">
        <Button to={photos} icon="photo_camera" className="flex-[1_1_14rem] sm:flex-none">{t('faceEnroll.takePhotos')}</Button>
        <Button look="link" onClick={() => { putOffFaceAgain(); setPutOff(true); }}>{t('faceEnroll.notNow')}</Button>
      </div>
    </Card>
  );
}
