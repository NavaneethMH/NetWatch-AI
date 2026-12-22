import React from 'react';
import {
  LayoutDashboard,
  Network,
  Layers,
  History,
  Wifi,
  Bell,
  GitCommit,
  Activity,
  ShieldCheck
} from 'lucide-react';
import type { ActivePage } from '../../types/telemetry';
import { pageHref, PAGE_TITLES } from '../../hooks/useHashRoute';

interface SidebarProps {
  id: string;
  activePage: ActivePage;
  isOpen: boolean;
  onNavigate: () => void;
  interfaceCount?: number;
  activeAlertCount?: number;
  onlineDeviceCount?: number;
  connectionCount?: number;
  /** Undefined until the stream reports it; the badge stays hidden until then. */
  protocolStatus?: string;
  /** null while the first session check is pending. */
  signedIn?: boolean | null;
}

interface NavEntry {
  page: ActivePage;
  icon: React.ReactNode;
  counter?: React.ReactNode;
  counterLabel?: string;
  counterClass?: string;
}

export const Sidebar: React.FC<SidebarProps> = ({
  id,
  activePage,
  isOpen,
  onNavigate,
  interfaceCount = 0,
  activeAlertCount = 0,
  onlineDeviceCount = 0,
  connectionCount = 0,
  protocolStatus,
  signedIn = null,
}) => {
  const protocolsLive = protocolStatus === 'LIVE';

  const entries: NavEntry[] = [
    { page: 'overview', icon: <LayoutDashboard size={15} /> },
    { page: 'network', icon: <Network size={15} /> },
    {
      page: 'interfaces',
      icon: <Layers size={15} />,
      counter: interfaceCount > 0 ? interfaceCount : undefined,
      counterLabel: `${interfaceCount} interfaces`,
    },
    {
      page: 'connections',
      icon: <GitCommit size={15} />,
      counter: connectionCount > 0 ? connectionCount : undefined,
      counterLabel: `${connectionCount} connections`,
    },
    {
      page: 'protocols',
      icon: <Activity size={15} />,
      counter: protocolsLive ? 'Live' : protocolStatus === 'PERMISSION_REQUIRED' ? 'Admin' : undefined,
      counterLabel: protocolsLive ? 'capturing' : 'needs administrator rights',
      counterClass: protocolsLive ? 'text-live' : '',
    },
    { page: 'history', icon: <History size={15} /> },
    {
      page: 'alerts',
      icon: <Bell size={15} />,
      counter: activeAlertCount > 0 ? activeAlertCount : undefined,
      counterLabel: `${activeAlertCount} active alerts`,
      counterClass: 'text-warning',
    },
    {
      page: 'devices',
      icon: <Wifi size={15} />,
      counter: onlineDeviceCount > 0 ? onlineDeviceCount : undefined,
      counterLabel: `${onlineDeviceCount} devices online`,
    },
  ];

  return (
    <aside id={id} className={`noc-sidebar${isOpen ? ' is-open' : ''}`}>
      <nav className="noc-nav-group" aria-label="Main">
        <span className="noc-nav-label" aria-hidden="true">Operations</span>

        {entries.map(entry => {
          const active = activePage === entry.page;
          return (
            <a
              key={entry.page}
              href={pageHref(entry.page)}
              className={`noc-nav-item${active ? ' active' : ''}`}
              aria-current={active ? 'page' : undefined}
              id={`nav-${entry.page}`}
              onClick={onNavigate}
            >
              <span aria-hidden="true" style={{ display: 'flex' }}>{entry.icon}</span>
              <span>{PAGE_TITLES[entry.page]}</span>
              {entry.counter !== undefined && (
                <>
                  <span
                    className={`noc-nav-counter mono ${entry.counterClass ?? ''}`}
                    style={typeof entry.counter === 'string' ? { fontSize: '12px' } : undefined}
                    aria-hidden="true"
                  >
                    {entry.counter}
                  </span>
                  <span className="sr-only">, {entry.counterLabel}</span>
                </>
              )}
            </a>
          );
        })}
      </nav>

      <nav className="noc-nav-group" aria-label="Security">
        <span className="noc-nav-label" aria-hidden="true">Security</span>
        <a
          href={pageHref('security')}
          className={`noc-nav-item${activePage === 'security' ? ' active' : ''}`}
          aria-current={activePage === 'security' ? 'page' : undefined}
          id="nav-security"
          onClick={onNavigate}
        >
          <span aria-hidden="true" style={{ display: 'flex' }}><ShieldCheck size={15} /></span>
          <span>{PAGE_TITLES.security}</span>
          {signedIn !== null && (
            <>
              <span className={`noc-nav-status ${signedIn ? 'tone-ok' : 'tone-warning'}`} aria-hidden="true">
                {signedIn ? 'Signed in' : 'Signed out'}
              </span>
              <span className="sr-only">, {signedIn ? 'signed in' : 'signed out'}</span>
            </>
          )}
        </a>
      </nav>

      <div className="noc-sidebar-footer">
        <div className="noc-host-chip">
          <span className="noc-host-label">Dashboard address</span>
          <span className="noc-host-val mono">{window.location.hostname || 'localhost'}</span>
        </div>
      </div>
    </aside>
  );
};
