import React, { lazy, memo, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { useTelemetry } from './hooks/useTelemetry';
import { useHashRoute } from './hooks/useHashRoute';
import { Header } from './components/layout/Header';
import { Sidebar } from './components/layout/Sidebar';
import { ConnectionBanner } from './components/layout/ConnectionBanner';
import { AuthModal } from './components/modals/AuthModal';
import { OverviewPage } from './pages/OverviewPage';
import { InterfacesPage } from './pages/InterfacesPage';
import { NetworkPage } from './pages/NetworkPage';
import { ErrorBoundary } from './components/ui/ErrorBoundary';
import { checkSession } from './utils/auth';
import type { SessionStatus } from './utils/auth';
// All styles load here, not with the pages that load later: the shared design-system
// rules in system.css win only because they come last.
import './devices.css';
import './connections.css';
import './protocols.css';
import './system.css';

// Loaded on first visit, and rendered again only when their own data changes
// rather than on every live update.
const loadHistory = () => import('./pages/HistoryPage');
const loadAlerts = () => import('./pages/AlertsPage');
const loadDevices = () => import('./pages/DevicesPage');
const loadConnections = () => import('./pages/ConnectionsPage');
const loadProtocols = () => import('./pages/ProtocolsPage');
const loadSecurity = () => import('./pages/SecurityPage');
const HistoryPage = memo(lazy(() => loadHistory().then(m => ({ default: m.HistoryPage }))));
const AlertsPage = memo(lazy(() => loadAlerts().then(m => ({ default: m.AlertsPage }))));
const DevicesPage = memo(lazy(() => loadDevices().then(m => ({ default: m.DevicesPage }))));
const ConnectionsPage = memo(lazy(() => loadConnections().then(m => ({ default: m.ConnectionsPage }))));
const ProtocolsPage = memo(lazy(() => loadProtocols().then(m => ({ default: m.ProtocolsPage }))));
const SecurityPage = memo(lazy(() => loadSecurity().then(m => ({ default: m.SecurityPage }))));

/** Fetched in the background soon after start, so every page still opens if the backend goes down. */
const PRELOAD_AFTER_MS = 3_000;
const preloadPages = () => {
  const loadChart = () => import('./components/charts/ThroughputChart');
  for (const load of [loadChart, loadAlerts, loadConnections, loadDevices, loadProtocols, loadSecurity, loadHistory]) {
    load().catch(() => { /* tried again when the page is opened */ });
  }
};

const NAV_ID = 'primary-navigation';
const SIGNED_OUT: SessionStatus = { authenticated: false, authMethod: null, expiresIn: null, mfaRequired: null };

const PageLoading: React.FC = () => (
  <div className="noc-card noc-state" aria-busy="true">
    <span className="noc-skeleton" style={{ width: '60%' }} />
    <span className="noc-skeleton" style={{ width: '80%' }} />
    <span className="sr-only">Loading page…</span>
  </div>
);

export const App: React.FC = () => {
  const [activePage] = useHashRoute();
  const [navOpen, setNavOpen] = useState(false);
  const [authOpen, setAuthOpen] = useState(false);
  const [session, setSession] = useState<SessionStatus | null>(null);
  const mainRef = useRef<HTMLElement>(null);
  const firstRender = useRef(true);

  const {
    systemData,
    networkData,
    latencyData,
    healthScore,
    alertsSummary,
    deviceSummary,
    connectionSummary,
    protocolSummary,
    connState,
    connIssue,
    storageOk,
    nextRetryAt,
    metricHistory,
    lastMessageTime,
    lastSyncFormatted,
    liveChartPoints,
    reconnect,
    activeInterfaceName
  } = useTelemetry(60);

  // While reconnecting, what is on screen is still the old data.
  const isOffline = connState === 'OFFLINE' || (connState === 'CONNECTING' && lastMessageTime !== null);

  const refreshSession = useCallback(() => {
    checkSession().then(setSession);
  }, []);

  useEffect(() => {
    refreshSession();
  }, [refreshSession]);

  useEffect(() => {
    const timer = window.setTimeout(preloadPages, PRELOAD_AFTER_MS);
    return () => window.clearTimeout(timer);
  }, []);

  // A rejected stream means the session is gone, whatever we thought before.
  const signedIn = !!session?.authenticated && connIssue !== 'auth';

  // Close the drawer whenever the page changes, including via back/forward.
  const [drawerPage, setDrawerPage] = useState(activePage);
  if (drawerPage !== activePage) {
    setDrawerPage(activePage);
    setNavOpen(false);
  }

  // After navigating, move focus to the new page so keyboard and
  // screen-reader users land on the content, not the old link.
  useEffect(() => {
    if (firstRender.current) {
      firstRender.current = false;
      return;
    }
    mainRef.current?.focus({ preventScroll: true });
    mainRef.current?.scrollTo?.({ top: 0 });
  }, [activePage]);

  // Escape closes the drawer.
  useEffect(() => {
    if (!navOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setNavOpen(false);
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [navOpen]);

  const openAuth = useCallback(() => setAuthOpen(true), []);
  const closeAuth = useCallback(() => {
    setAuthOpen(false);
    refreshSession();
  }, [refreshSession]);
  // After signing in or out, re-read the session and restart the live stream.
  const handleAuthSaved = useCallback(() => {
    refreshSession();
    reconnect();
  }, [refreshSession, reconnect]);

  const skipToContent = (e: React.MouseEvent<HTMLAnchorElement>) => {
    // A plain #fragment link would be read as a route, so move focus by hand.
    e.preventDefault();
    mainRef.current?.focus();
  };

  return (
    <div className="noc-app-shell">
      <a href="#main-content" className="noc-skip-link" onClick={skipToContent}>
        Skip to content
      </a>

      <Header
        connState={connState}
        signedOut={connIssue === 'auth'}
        storageOk={storageOk}
        activeInterface={activeInterfaceName}
        lastSyncFormatted={lastSyncFormatted}
        hasSession={signedIn}
        navOpen={navOpen}
        navId={NAV_ID}
        onToggleNav={() => setNavOpen(open => !open)}
        onOpenAuth={openAuth}
        onReconnect={reconnect}
      />

      <ConnectionBanner
        connState={connState}
        connIssue={connIssue}
        storageOk={storageOk}
        nextRetryAt={nextRetryAt}
        lastMessageTime={lastMessageTime}
        onSignIn={openAuth}
        onRetry={reconnect}
      />

      <div className="noc-body-layout">
        <Sidebar
          id={NAV_ID}
          activePage={activePage}
          isOpen={navOpen}
          onNavigate={() => setNavOpen(false)}
          interfaceCount={systemData?.interfaces?.length ?? 0}
          activeAlertCount={alertsSummary?.total_active ?? 0}
          onlineDeviceCount={deviceSummary?.online ?? 0}
          connectionCount={connectionSummary?.total ?? 0}
          protocolStatus={protocolSummary?.status}
          signedIn={session === null ? null : signedIn}
        />
        <div
          className={`noc-nav-backdrop${navOpen ? ' is-open' : ''}`}
          onClick={() => setNavOpen(false)}
          aria-hidden="true"
        />

        <main className="noc-main-content" id="main-content" ref={mainRef} tabIndex={-1}>
          <ErrorBoundary key={activePage} subject="This page">
          <Suspense fallback={<PageLoading />}>
          {activePage === 'overview' && (
            <OverviewPage
              system={systemData}
              network={networkData}
              latency={latencyData}
              health={healthScore}
              alerts={alertsSummary}
              devices={deviceSummary}
              connections={connectionSummary}
              protocols={protocolSummary}
              connState={connState}
              storageOk={storageOk}
              activeInterface={activeInterfaceName}
              liveChartPoints={liveChartPoints}
              metricHistory={metricHistory}
              isOffline={isOffline}
              onOpenAuth={openAuth}
            />
          )}

          {activePage === 'network' && (
            <NetworkPage
              liveChartPoints={liveChartPoints}
              totals={systemData?.network_totals}
              latency={latencyData}
              isOffline={isOffline}
              onOpenAuth={openAuth}
            />
          )}

          {activePage === 'interfaces' && (
            <InterfacesPage
              system={systemData}
              network={networkData}
              isOffline={isOffline}
            />
          )}

          {activePage === 'history' && <HistoryPage onOpenAuth={openAuth} />}

          {activePage === 'alerts' && <AlertsPage alertsSummary={alertsSummary} onOpenAuth={openAuth} />}

          {activePage === 'devices' && <DevicesPage deviceSummary={deviceSummary} onOpenAuth={openAuth} />}

          {activePage === 'connections' && <ConnectionsPage connectionSummary={connectionSummary} onOpenAuth={openAuth} />}

          {activePage === 'protocols' && <ProtocolsPage protocolSummary={protocolSummary} onOpenAuth={openAuth} />}

          {activePage === 'security' && (
            <SecurityPage
              session={signedIn && session ? session : SIGNED_OUT}
              checking={session === null}
              onOpenAuth={openAuth}
              onSignedOut={handleAuthSaved}
            />
          )}
          </Suspense>
          </ErrorBoundary>
        </main>
      </div>

      <AuthModal isOpen={authOpen} onClose={closeAuth} onSaved={handleAuthSaved} />
    </div>
  );
};

export default App;
