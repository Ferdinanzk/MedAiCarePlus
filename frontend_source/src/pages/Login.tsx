import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router-dom';
import { aiApi } from '../lib/ai-api';
import { setFaceSession } from '../lib/face-auth';
import Button from '../components/ui/Button';
import Card from '../components/ui/Card';
import { TextField } from '../components/ui/Field';
import Frame from '../components/ui/Frame';
import Icon from '../components/ui/Icon';
import Notice from '../components/ui/Notice';
import { Choices } from '../components/ui/Steps';
import Xiaoci from '../components/ui/Xiaoci';

const FRAME_COUNT = 5;
const FRAME_GAP_MS = 200;
const REASON_KEYS: Record<string, string> = {
  come_closer: 'login.face.comeCloser',
  no_face: 'login.face.comeCloser',
  two_faces: 'login.face.twoFaces',
  not_live: 'login.face.notLive',
  unknown: 'login.face.unknown',
};
/** Refusals that the same press can still solve; after any other one the sentence offers the email login. */
const TRY_AGAIN = [REASON_KEYS.come_closer, REASON_KEYS.two_faces, REASON_KEYS.not_live, 'login.cameraWait'];

const LEGAL_LINK = 'inline-flex min-h-[48px] items-center px-gutter-sm text-center font-label text-label-md text-tertiary underline underline-offset-4';

/** Signing in: with the face, or with email and password. The camera opens only after a press. */
export default function Login() {
  const { t } = useTranslation();
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const mountedRef = useRef(true);
  const startingRef = useRef(false);
  const answerRef = useRef<HTMLDivElement>(null);
  const [way, setWay] = useState<'face' | 'email'>('face');
  const [loading, setLoading] = useState(false);
  /** The key of what went wrong, so that it follows a change of the language. */
  const [error, setError] = useState('');
  const [cameraOn, setCameraOn] = useState(false);
  const [videoReady, setVideoReady] = useState(false);

  // Email login state
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      streamRef.current?.getTracks().forEach((track) => track.stop());
    };
  }, []);

  const startCamera = async () => {
    if (startingRef.current) return;
    startingRef.current = true;
    setError('');
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: 'user' },
      });
      if (!mountedRef.current || !videoRef.current) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      streamRef.current = stream;
      videoRef.current.srcObject = stream;
      setCameraOn(true);
    } catch {
      if (mountedRef.current) setError('login.cameraDenied');
    } finally {
      startingRef.current = false;
    }
  };

  const stopCamera = () => {
    streamRef.current?.getTracks().forEach((track) => track.stop());
    streamRef.current = null;
    if (videoRef.current) videoRef.current.srcObject = null;
    setCameraOn(false);
    setVideoReady(false);
  };

  const choose = (next: 'face' | 'email') => {
    setError('');
    if (next === 'email') stopCamera();
    setWay(next);
  };

  const debounceRef = useRef(false);

  const handleFaceLogin = async () => {
    if (!videoRef.current || !cameraOn || !videoReady) return;
    if (debounceRef.current) return;
    debounceRef.current = true;
    setTimeout(() => { debounceRef.current = false; }, 300);

    const video = videoRef.current;
    if (!video.videoWidth || !video.videoHeight || video.readyState < 2) {
      setError('login.cameraWait');
      return;
    }
    setLoading(true);
    setError('');

    try {
      const canvas = document.createElement('canvas');
      canvas.width = video.videoWidth;
      canvas.height = video.videoHeight;
      const ctx = canvas.getContext('2d');
      if (!ctx) throw new Error('Canvas not available');

      // 5 frames, 200 ms apart (about 1 s), then one request.
      const frames: File[] = [];
      for (let i = 0; i < FRAME_COUNT; i++) {
        if (i > 0) await new Promise((r) => setTimeout(r, FRAME_GAP_MS));
        ctx.drawImage(video, 0, 0);
        const blob = await new Promise<Blob>((resolve) =>
          canvas.toBlob((b) => resolve(b!), 'image/jpeg', 0.9)
        );
        frames.push(new File([blob], `face${i}.jpg`, { type: 'image/jpeg' }));
      }

      let result;
      try {
        result = await aiApi.faceLogin(frames);
      } catch (e: unknown) {
        console.error('[faceLogin] network/parse error:', e);
        throw e;
      }

      if (result.error && (result.error.includes('HTTP') || result.error === 'Model not loaded')) {
        setError('login.unavailable');
      } else if (result.identified && result.name && result.token) {
        setFaceSession({ name: result.name, loginAt: new Date().toISOString(), u_id: result.u_id }, result.token);
        window.location.href = '/dashboard';
      } else if (result.identified && result.name) {
        setError('login.failed');
      } else {
        setError(REASON_KEYS[result.reason ?? 'unknown'] ?? 'login.face.unknown');
      }
    } catch {
      setError('login.failed');
    }
    setLoading(false);
  };

  const handleEmailLogin = async (e: FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError('');
    try {
      const res = await fetch('/api/auth/email-login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: email.trim().toLowerCase(), password }),
      });
      const data = await res.json();
      if (!res.ok || !data.success) {
        setError(res.status >= 500 ? 'login.failed' : 'login.wrongPassword');
      } else {
        setFaceSession(
          { name: data.user.name, loginAt: new Date().toISOString(), u_id: data.user.id },
          data.token
        );
        window.location.href = '/dashboard';
      }
    } catch {
      setError('settings.networkError');
    }
    setLoading(false);
  };

  // The answer can come below the edge of a low screen, and then the press seems to have done nothing.
  useEffect(() => { if (error) answerRef.current?.scrollIntoView({ block: 'nearest' }); }, [error]);

  const problem = error && (
    <div ref={answerRef} className="w-full">
      <Notice role="alert" icon="error" tone="error" className="text-left"
        action={way === 'face' && !TRY_AGAIN.includes(error)
          && <Button look="link" icon="mail" end="chevron_right" onClick={() => choose('email')}>{t('login.useEmail')}</Button>}>
        {t(error)}
      </Notice>
    </div>
  );

  return (
    <Frame>
      <div className="mx-auto grid max-w-4xl grid-cols-1 items-center gap-gutter-lg pt-gutter-sm md:grid-cols-12">
        <section className="flex flex-col items-center gap-gutter-md text-center md:col-span-5 md:items-start md:text-left">
          <span className="flex h-16 w-16 shrink-0 items-center justify-center rounded-xl bg-primary text-headline-lg text-on-primary shadow-sm">
            <Icon name="health_and_safety_fill" />
          </span>
          <div className="flex flex-col gap-gutter-xs">
            <h1 className="font-headline text-headline-lg text-balance text-on-surface [overflow-wrap:anywhere]">
              {/* Set very large, the name breaks between its words */}
              {t('login.welcome').replace('MedAiCare', 'MedAi\u200bCare\u200b')}
            </h1>
            <p className="font-body text-body-lg text-pretty text-on-surface-variant">{t('login.intro')}</p>
          </div>
          <span className="hidden md:block"><Xiaoci size="xl" /></span>
        </section>

        <Card soft raised className="min-w-0 md:col-span-7">
          <Choices pill white label={t('login.wayLabel')} value={way} onChange={choose} options={[
            { value: 'face', label: t('login.withFaceTab'), icon: 'face' }, { value: 'email', label: t('register.email'), icon: 'mail' }]} />

          {way === 'face' ? (
            <div className="flex flex-col items-center gap-gutter-md pt-gutter-sm text-center">
              {/* Like a mirror, as everywhere a person sees their own face; the pictures sent are not turned. */}
              <div className={`relative flex shrink-0 flex-col items-center justify-center gap-gutter-xs overflow-hidden rounded-full border-2 ${
                cameraOn ? 'h-[min(15rem,70vw,38vh)] w-[min(15rem,70vw,38vh)] border-primary bg-on-surface'
                  : 'h-[min(11rem,70vw)] w-[min(11rem,70vw)] border-dashed border-tertiary/60 bg-tertiary-container/30 p-gutter-md text-tertiary'}`}>
                <video ref={videoRef} autoPlay playsInline muted onLoadedMetadata={() => setVideoReady(true)}
                  className={`absolute inset-0 h-full w-full object-cover [transform:scaleX(-1)] ${cameraOn ? '' : 'invisible'}`} />
                {!cameraOn && (
                  <>
                    <Icon name="face_retouching_natural" className="text-display-lg-mobile" />
                    <span className="font-label text-label-md [overflow-wrap:anywhere]">{t('login.lookHere')}</span>
                  </>
                )}
              </div>
              <p className="font-body text-body-md text-pretty text-on-surface-variant">{t(cameraOn ? 'login.faceInFrame' : 'login.faceHint')}</p>
              {cameraOn ? (
                <Button look="filled" icon="sensor_occupied" busy={loading} disabled={!videoReady} onClick={handleFaceLogin} className="w-full">
                  {t(loading ? 'login.face.scanning' : 'login.withFace')}
                </Button>
              ) : <Button look="filled" icon="sensor_occupied" onClick={startCamera} className="w-full">{t('login.startFace')}</Button>}
              {problem}
            </div>
          ) : (
            <form onSubmit={handleEmailLogin} className="flex flex-col gap-gutter-md pt-gutter-sm">
              <TextField label={t('register.email')} type="email" autoComplete="username" value={email} required placeholder="your@email.com"
                onChange={(e) => setEmail(e.target.value)} />
              <TextField label={t('register.password')} type="password" autoComplete="current-password" value={password} required placeholder="••••••••"
                onChange={(e) => setPassword(e.target.value)} />
              <Button look="filled" type="submit" icon="login" busy={loading} className="w-full">{t(loading ? 'common.loading' : 'register.loginLink')}</Button>
              {problem}
            </form>
          )}

          <div className="mt-gutter-sm flex flex-col items-center gap-gutter-sm border-t border-outline-variant/40 pt-gutter-sm">
            <Button to="/register" className="w-full">{t('login.newHere')}</Button>
            <div className="flex flex-wrap justify-center gap-x-gutter-sm">
              <Link to="/terms" className={LEGAL_LINK}>{t('register.terms.termsLink')}</Link>
              <Link to="/privacy" className={LEGAL_LINK}>{t('register.terms.privacyLink')}</Link>
            </div>
          </div>
        </Card>
      </div>
    </Frame>
  );
}
