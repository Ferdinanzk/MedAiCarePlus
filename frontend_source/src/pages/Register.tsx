import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { useNavigate } from 'react-router-dom';
import { setFaceSession } from '../lib/face-auth';
import { legalLanguage, useLegalDocument, type LegalResponse } from '../lib/consent-api';
import LegalDocument from '../components/LegalDocument';
import Button from '../components/ui/Button';
import Card from '../components/ui/Card';
import Disc from '../components/ui/Disc';
import { TextField } from '../components/ui/Field';
import FormEnd from '../components/ui/FormEnd';
import Frame from '../components/ui/Frame';
import { PageTitle } from '../components/ui/Heading';
import Notice from '../components/ui/Notice';
import { Failed, Loading } from '../components/ui/States';
import { Steps } from '../components/ui/Steps';
import Tick from '../components/ui/Tick';
import { useConfirm } from '../components/ui/useConfirm';

const EMPTY = { name: '', email: '', password: '', confirmPassword: '' };
type Values = typeof EMPTY;
type Problems = Partial<Record<keyof Values, string>>;

/** What is missing or wrong in the form, each said under its own line. */
function problemsOf(values: Values, emailWrong: boolean): Problems {
  const problems: Problems = {};
  if (!values.name.trim()) problems.name = 'register.missingName';
  if (!values.email.trim()) problems.email = 'register.missingEmail';
  else if (emailWrong) problems.email = 'register.wrongEmail';
  if (values.password.length < 6) problems.password = 'register.shortPassword';
  else if (values.password !== values.confirmPassword) problems.confirmPassword = 'register.differentPasswords';
  return problems;
}

/** A name or an email that another account has (the server answers with the database's own words) belongs to its line. */
function takenProblem(answer: unknown): Problems | null {
  const text = typeof answer === 'string' ? answer : '';
  return text.includes('user_email_key') ? { email: 'register.emailTaken' }
    : text.includes('user_face_label_key') ? { name: 'register.nameTaken' } : null;
}

/** A new account in three steps: who it is for, the notice to agree to, done. One request, at the end of the second. */
export default function Register() {
  const { t, i18n } = useTranslation();
  const navigate = useNavigate();
  const { ask, confirmWindow } = useConfirm();
  const { legal, loading: legalLoading, failed: legalFailed, reload: reloadLegal } = useLegalDocument(i18n.language);
  const [step, setStep] = useState<0 | 1 | 2>(0);
  const [values, setValues] = useState(EMPTY);
  const [problems, setProblems] = useState<Problems>({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [agreedDocument, setAgreedDocument] = useState<LegalResponse | null>(null);
  const agreed = !!legal && agreedDocument === legal;

  const go = (next: 0 | 1 | 2) => {
    setStep(next);
    window.scrollTo(0, 0);
  };
  const line = (key: keyof Values) => ({
    value: values[key],
    error: problems[key] && t(problems[key]),
    onChange: (event: { target: { value: string } }) => {
      setValues({ ...values, [key]: event.target.value });
      setProblems({ ...problems, [key]: undefined });
    },
  });

  const toTerms = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const email = event.currentTarget.elements.namedItem('email') as HTMLInputElement;
    const found = problemsOf(values, email.validity.typeMismatch);
    setProblems(found);
    setError('');
    const first = Object.keys(EMPTY).find((key) => found[key as keyof Values]);
    if (first) (event.currentTarget.elements.namedItem(first) as HTMLInputElement).focus();
    else go(1);
  };

  const leave = async () => {
    const typed = Object.values(values).some((value) => value !== '');
    if (!typed || await ask(t('register.leaveConfirm'), { yes: t('register.leave'), no: t('register.stay') })) navigate('/login');
  };

  const handleRegister = async (event: FormEvent) => {
    event.preventDefault();
    if (loading) return;
    if (!legal || legal.language !== legalLanguage(i18n.language)) {
      reloadLegal();
      setAgreedDocument(null);
      return;
    }
    if (!agreed) { setError('register.terms.mustAgree'); return; }
    setLoading(true);
    setError('');

    try {
      const name = values.name.trim();
      const res = await fetch('/api/auth/register', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name,
          face_label: name,
          email: values.email.trim().toLowerCase(),
          password: values.password,
          consent: {
            terms_version: legal.terms_version,
            language: legal.language,
            document_sha256: legal.sha256,
            scopes: { core: true },
          },
        }),
      });

      const data = await res.json();

      if (!res.ok || !data.success) {
        const answer = data.error || data.detail;
        const taken = takenProblem(answer);
        if (res.status === 409 || ['stale_terms_version', 'document_hash_mismatch'].includes(answer)) {
          reloadLegal();
          setAgreedDocument(null);
          setError('legal.documentChanged');
        } else if (taken) {
          setProblems(taken);
          go(0);
        } else {
          setError('register.failed');
        }
        setLoading(false);
        return;
      }

      // Set face session using the token returned by the backend
      setFaceSession({ name, loginAt: new Date().toISOString(), u_id: data.u_id }, data.token);
      setLoading(false);
      go(2);
    } catch {
      setError('register.failed');
      setLoading(false);
    }
  };

  return (
    <Frame back={step === 2 ? undefined : { to: '/login', label: t('register.loginLink') }}>
      <div className="flex flex-col gap-section">
        <div className="flex flex-col gap-gutter-md">
          <PageTitle>{t('register.title')}</PageTitle>
          <Steps label={t('register.title')} now={step}
            steps={[{ label: t('register.stepDetails') }, { label: t('register.stepTerms') }, { label: t('register.step3Done') }]} />
        </div>

        {step === 0 && (
          <div className="mx-auto flex w-full max-w-xl flex-col gap-gutter-md">
            <Card as="div" soft raised>
              <form noValidate onSubmit={toTerms} className="flex flex-col gap-gutter-md">
                <h2 className="font-headline text-headline-md text-on-surface">{t('register.detailsTitle')}</h2>
                <TextField name="name" label={t('register.name')} autoComplete="name" placeholder={t('register.namePlaceholder')} {...line('name')} />
                <TextField name="email" type="email" label={t('register.email')} autoComplete="email" placeholder="your@email.com" {...line('email')} />
                <TextField name="password" type="password" label={t('register.passwordLabel')} autoComplete="new-password" placeholder="••••••••" {...line('password')} />
                <TextField name="confirmPassword" type="password" label={t('register.confirmPassword')} autoComplete="new-password" placeholder="••••••••" {...line('confirmPassword')} />
                <div className="flex flex-col gap-gutter-sm pt-gutter-xs sm:flex-row">
                  <Button look="filled" type="submit" className="sm:flex-1">{t('register.toTerms')}</Button>
                  <Button onClick={() => void leave()}>{t('common.cancel')}</Button>
                </div>
              </form>
            </Card>
            <Notice icon="face" action={<Button look="link" to="/login" end="chevron_right">{t('register.haveAccount')}</Button>}>
              {t('register.faceOnce')}
            </Notice>
          </div>
        )}

        {step === 1 && (
          <form onSubmit={handleRegister} className="mx-auto flex w-full max-w-2xl flex-col gap-gutter-md">
            {legalLoading && <Loading />}
            {legalFailed && <Failed title={t('legal.loadFailed')} onRetry={reloadLegal} />}
            {legal && <Card soft raised><LegalDocument document={legal.document} /></Card>}
            <FormEnd page show={!!error}>
              {error && <Notice role="alert" icon="error" tone="error">{t(error)}</Notice>}
              {legal && (
                <div className="flex">
                  <Tick checked={agreed} onChange={(on) => { setAgreedDocument(on ? legal : null); setError(''); }}>
                    {t('register.terms.checkboxLabel')}{t('register.terms.termsLink')}{t('register.terms.and')}{t('register.terms.privacyLink')}
                  </Tick>
                </div>
              )}
              <div className="flex flex-col gap-gutter-sm sm:flex-row">
                <Button look="filled" type="submit" disabled={!agreed} busy={loading} className="sm:flex-1">
                  {t(loading ? 'register.creatingAccount' : 'register.submit')}
                </Button>
                <Button disabled={loading} onClick={() => go(0)}>{t('register.back')}</Button>
              </div>
            </FormEnd>
          </form>
        )}

        {step === 2 && (
          <Card raised className="mx-auto w-full max-w-xl items-center text-center">
            <Disc icon="check_circle_fill" tone="full" size="lg" />
            <h2 className="font-headline text-headline-lg text-balance text-on-surface">{t('register.success')}</h2>
            <p className="font-body text-body-lg text-pretty text-on-surface-variant">{t('register.nextSetup')}</p>
            <Button look="filled" end="arrow_forward" className="w-full" onClick={() => { window.location.href = '/onboarding'; }}>{t('register.goOn')}</Button>
          </Card>
        )}
      </div>
      {confirmWindow}
    </Frame>
  );
}
