import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTelemetry } from './hooks/useTelemetry';
import { useHashRoute } from './hooks/useHashRoute';
import { Header } from './components/layout/Header';
import { Sidebar } from './components/layout/Sidebar';
import { ConnectionBanner } from './components/layout/ConnectionBanner';
import { AuthModal } from './components/modals/AuthModal';
import { OverviewPage } from './pages/OverviewPage';
import { InterfacesPage } from './pages/InterfacesPage';
import { HistoryPage } from './pages/HistoryPage';
import { NetworkPage } from './pages/NetworkPage';
import { AlertsPage } from './pages/AlertsPage';
import { DevicesPage } from './pages/DevicesPage';
import { ConnectionsPage } from './pages/ConnectionsPage';
import { ProtocolsPage } from './pages/ProtocolsPage';
import { checkSession } from './utils/auth';

const NAV_ID = 'primary-navigation';

export const App: React.FC = () => {
  const [activePage] = useHashRoute();
  const [navOpen, setNavOpen] = useState(false);
  const [authOpen, setAuthOpen] = useState(false);
  const [hasSession, setHasSession] = useState(false);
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
    nextRetryAt,
    metricHistory,
    lastMessageTime,
    lastSyncFormatted,
    liveChartPoints,
    reconnect,
    activeInterfaceName
  } = useTelemetry(60);

  const isOffline = connState === 'OFFLINE';

  const refreshSession = useCallback(() => {
    checkSession().then(status => setHasSession(status.authenticated));
  }, []);

  useEffect(() => {
    refreshSession();
  }, [refreshSession]);

  // A rejected stream means the session is gone, whatever we thought before.
  const signedIn = hasSession && connIssue !== 'auth';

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
  const handleAuthSaved = useCallback((authenticated: boolean) => {
    setHasSession(authenticated);
    reconnect();
  }, [reconnect]);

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
          protocolStatus={protocolSummary?.status ?? 'PERMISSION_REQUIRED'}
        />
        <div
          className={`noc-nav-backdrop${navOpen ? ' is-open' : ''}`}
          onClick={() => setNavOpen(false)}
          aria-hidden="true"
        />

        <main className="noc-main-content" id="main-content" ref={mainRef} tabIndex={-1}>
          {activePage === 'overview' && (
            <OverviewPage
              system={systemData}
              network={networkData}
              latency={latencyData}
              health={healthScore}
              liveChartPoints={liveChartPoints}
              metricHistory={metricHistory}
              isOffline={isOffline}
            />
          )}

          {activePage === 'network' && (
            <NetworkPage
              liveChartPoints={liveChartPoints}
              totals={systemData?.network_totals}
              latency={latencyData}
              isOffline={isOffline}
            />
          )}

          {activePage === 'interfaces' && (
            <InterfacesPage
              system={systemData}
              network={networkData}
            />
          )}

          {activePage === 'history' && <HistoryPage />}

          {activePage === 'alerts' && <AlertsPage alertsSummary={alertsSummary} />}

          {activePage === 'devices' && <DevicesPage deviceSummary={deviceSummary} />}

          {activePage === 'connections' && <ConnectionsPage connectionSummary={connectionSummary} />}

          {activePage === 'protocols' && <ProtocolsPage protocolSummary={protocolSummary} />}
        </main>
      </div>

      <AuthModal isOpen={authOpen} onClose={closeAuth} onSaved={handleAuthSaved} />
    </div>
  );
};

export default App;
