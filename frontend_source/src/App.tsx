import { BrowserRouter, Routes, Route, Navigate, Outlet } from 'react-router-dom';
import { rememberWantedLineDraft } from './lib/line-drafts';
import { useState, useEffect, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { getFaceSession, type FaceAuthUser } from './lib/face-auth';
import { ConsentApiError, fetchConsentStatus, logoutAccount, watchConsentRequired } from './lib/consent-api';
import './i18n';

import Layout from './components/Layout';
import Login from './pages/Login';
import Dashboard from './pages/Dashboard';
import Medications from './pages/Medications';
import Today from './pages/Today';
import Schedule from './pages/Schedule';
import Intake from './pages/Intake';
import Emotion from './pages/Emotion';
import Scan from './pages/Scan';
import Family from './pages/Family';
import Onboarding from './pages/Onboarding';
import HistoryPage from './pages/History';
import Conversations from './pages/Conversations';
import Register from './pages/Register';
import Settings from './pages/Settings';
import ConsentGate from './components/ConsentGate';
import Button from './components/ui/Button';
import Frame from './components/ui/Frame';
import { Failed, Loading } from './components/ui/States';
import LegalPage from './pages/LegalPage';
import PrivacySettings from './pages/PrivacySettings';

// Once, when the app loads: before a logged-out browser is sent to the login page and the address is lost.
rememberWantedLineDraft(window.location.pathname, window.location.search);

function App() {
  const { t } = useTranslation();
  const [faceUser] = useState<FaceAuthUser | null>(() => getFaceSession());
  const [consent, setConsent] = useState<'loading' | 'current' | 'required' | 'error'>('loading');
  const [statusAttempt, setStatusAttempt] = useState(0);

  const isLoggedIn = !!faceUser;

  useEffect(() => {
    if (!isLoggedIn) return;
    let active = true;
    let required = false;
    const stopWatching = watchConsentRequired(() => {
      required = true;
      if (active) setConsent('required');
    });
    fetchConsentStatus().then(
      status => { if (active && !required) setConsent(status.core_current ? 'current' : 'required'); },
      error => {
        if (!active || required) return;
        if (error instanceof ConsentApiError && error.status === 401) logoutAccount();
        else setConsent('error');
      },
    );
    return () => { active = false; stopWatching(); };
  }, [isLoggedIn, statusAttempt]);

  // Reactive onboarding check — updates when localStorage changes
  const [needsOnboarding, setNeedsOnboarding] = useState(() =>
    isLoggedIn && !localStorage.getItem('onboarding_complete')
  );

  useEffect(() => {
    const check = () => {
      setNeedsOnboarding(!!getFaceSession() && !localStorage.getItem('onboarding_complete'));
    };
    window.addEventListener('storage', check);
    return () => window.removeEventListener('storage', check);
  }, []);

  const rootRedirect = () => {
    if (!isLoggedIn) return "/login";
    if (needsOnboarding) return "/onboarding";
    return "/dashboard";
  };

  const protectedPage = (page: ReactNode, onboarding = false) => {
    if (!isLoggedIn) return <Navigate to="/login" />;
    if (consent === 'loading') return <Loading />;
    if (consent === 'error') return (
      <div className="flex flex-col items-center gap-gutter-md">
        <Failed title={t('legal.loadFailed')} onRetry={() => { setConsent('loading'); setStatusAttempt(value => value + 1); }} />
        <Button to="/privacy-settings">{t('legal.privacyCardTitle')}</Button>
      </div>
    );
    if (consent === 'required') return <ConsentGate />;
    return needsOnboarding && !onboarding ? <Navigate to="/onboarding" /> : page;
  };

  return (
    <BrowserRouter>
      <Routes>
        <Route path="/terms" element={<LegalPage />} />
        <Route path="/privacy" element={<LegalPage />} />
        <Route
          path="/login"
          element={isLoggedIn ? <Navigate to={rootRedirect()} /> : <Login />}
        />
        <Route
          path="/register"
          element={isLoggedIn ? <Navigate to={rootRedirect()} /> : <Register />}
        />
        <Route element={!isLoggedIn ? <Navigate to="/login" /> : consent === 'current' ? <Layout /> : (
          <Frame>{consent === 'loading' ? <Loading /> : <Outlet />}</Frame>
        )}>
          <Route
            path="/dashboard"
            element={protectedPage(<Dashboard />)}
          />
          <Route path="/today" element={protectedPage(<Today />)} />
          <Route
            path="/medications"
            element={protectedPage(<Medications />)}
          />
          <Route
            path="/schedule"
            element={protectedPage(<Schedule />)}
          />
          <Route
            path="/intake"
            element={protectedPage(<Intake />)}
          />
          <Route
            path="/intake/:medicationId"
            element={protectedPage(<Intake />)}
          />
          <Route
            path="/emotion"
            element={protectedPage(<Emotion />)}
          />
          <Route
            path="/scan"
            element={protectedPage(<Scan />)}
          />
          <Route
            path="/family"
            element={protectedPage(<Family />)}
          />
          <Route
            path="/history"
            element={protectedPage(<HistoryPage />)}
          />
          <Route
            path="/conversations"
            element={protectedPage(<Conversations />)}
          />
          <Route
            path="/settings/:section?"
            element={protectedPage(<Settings />)}
          />
          <Route
            path="/onboarding"
            element={protectedPage(<Onboarding />, true)}
          />
          <Route path="/privacy-settings" element={<PrivacySettings limited={consent !== 'current'} />} />
        </Route>
        <Route path="/" element={<Navigate to={rootRedirect()} />} />
      </Routes>
    </BrowserRouter>
  );
}

export default App;
