import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMenuAway } from '../hooks/useMenuAway';
import { aiApi } from '../lib/ai-api';
import { percent } from '../lib/dose-emotion';
import { moodOf } from '../lib/mood-days';
import { moodLook } from '../lib/mood-look';
import Button from './ui/Button';
import Card from './ui/Card';
import Disc from './ui/Disc';
import Icon from './ui/Icon';
import Notice from './ui/Notice';

/** What the camera reading found: the server's name of the mood, and how sure it is. */
export interface CameraMood {
  emotion_type: string;
  emotion_score?: number;
}

/** The patient's own camera: one picture is read when they press the button. The camera stops when this leaves the page. */
export default function MoodCamera({ onKeep }: { onKeep: (mood: CameraMood) => void }) {
  const { t } = useTranslation();
  const videoRef = useRef<HTMLVideoElement>(null);
  const [cameraOn, setCameraOn] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const [found, setFound] = useState<CameraMood | null>(null);

  useEffect(() => {
    let left = false;
    let stream: MediaStream | null = null;
    const stop = () => stream?.getTracks().forEach(track => track.stop());
    const start = async () => {
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user' } });
        if (left) { stop(); return; }
        if (videoRef.current) videoRef.current.srcObject = stream;
        setCameraOn(true);
      } catch {
        if (!left) setProblem('emotion.cameraBlocked');
      }
    };
    void start();
    return () => { left = true; stop(); };
  }, []);

  // From being opened until the mood is kept or the person goes back; not when it could not be opened
  useMenuAway(cameraOn || !problem);

  const look = async () => {
    const video = videoRef.current;
    if (!video || !cameraOn) return;
    setBusy(true);
    setProblem('');
    setFound(null);
    try {
      const canvas = document.createElement('canvas');
      canvas.width = video.videoWidth;
      canvas.height = video.videoHeight;
      const ctx = canvas.getContext('2d');
      if (!ctx) throw new Error('Canvas not available');
      ctx.drawImage(video, 0, 0);
      const blob = await new Promise<Blob>((resolve) => canvas.toBlob((b) => resolve(b!), 'image/jpeg', 0.9));
      const result = await aiApi.analyzeEmotion(new File([blob], 'emotion.jpg', { type: 'image/jpeg' }));
      if (result.error) setProblem('emotion.lookFailed');
      else if (result.detected && result.emotion_type) setFound({ emotion_type: result.emotion_type, emotion_score: result.emotion_score });
      else setProblem('emotion.noFace');
    } catch {
      setProblem('emotion.lookFailed');
    }
    setBusy(false);
  };

  const mood = found && moodOf(found.emotion_type);
  return (
    <Card raised className="low:grid low:grid-cols-2 low:items-start low:gap-gutter-lg">
      <div className="relative aspect-[4/3] overflow-hidden rounded-lg bg-on-surface">
        <video ref={videoRef} autoPlay playsInline muted className="h-full w-full object-cover" />
        {!cameraOn && (
          <div className="absolute inset-0 flex flex-col items-center justify-center gap-gutter-sm p-gutter-md text-center text-on-primary">
            <Icon name={problem ? 'videocam_off' : 'photo_camera'} className="text-headline-lg" />
            {!problem && <p className="font-body text-body-lg">{t('emotion.cameraStarting')}</p>}
          </div>
        )}
      </div>

      <div className="flex min-w-0 flex-col gap-gutter-md">
        {problem && <Notice role="alert" icon="error" tone="error">{t(problem)}</Notice>}

        {found && mood && (
          <div role="status" className="flex flex-wrap items-center gap-gutter-md rounded-lg bg-surface-container-low p-gutter-md">
            <Disc {...moodLook(mood)} size="lg" face />
            <div className="min-w-0 flex-[1_1_8rem]">
              <p className="font-headline text-headline-md text-on-surface">{t('emotion.looks', { mood: t(`emotion.${mood}`) })}</p>
              <p className="font-body text-body-md text-on-surface-variant">{t('emotion.sure', { percent: percent(found.emotion_score) })}</p>
            </div>
          </div>
        )}

        {found && <Button look="filled" icon="check_circle" onClick={() => onKeep(found)}>{t('emotion.keep')}</Button>}
        <Button look={found ? 'outlined' : 'filled'} icon="face" busy={busy} disabled={!cameraOn} onClick={() => void look()}>
          {t(busy ? 'emotion.looking' : found ? 'emotion.lookAgain' : 'emotion.look')}
        </Button>
        <p className="font-body text-body-md text-on-surface-variant">{t('emotion.disclaimer')}</p>
      </div>
    </Card>
  );
}
