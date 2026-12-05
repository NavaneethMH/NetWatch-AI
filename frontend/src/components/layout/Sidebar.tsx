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
  protocolStatus?: string;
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
  protocolStatus = 'PERMISSION_REQUIRED',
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
      counter: protocolsLive ? 'LIVE' : 'PERM',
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
        <span className="noc-nav-label" aria-hidden="true">OPERATIONS</span>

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
                    style={typeof entry.counter === 'string' ? { fontSize: '9px' } : undefined}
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

      <div className="noc-nav-group">
        <span className="noc-nav-label">SECURITY</span>
        <div className="noc-nav-item" style={{ cursor: 'default', opacity: 0.85 }}>
          <ShieldCheck size={15} style={{ color: 'var(--accent-cyan)' }} aria-hidden="true" />
          <span>Sessions & sign-in</span>
          <span className="noc-badge-phase tone-ok" style={{ background: 'var(--tone-bg)', color: 'var(--tone)', borderColor: 'var(--tone-border)' }}>
            ON
          </span>
        </div>
      </div>

      <div className="noc-sidebar-footer">
        <div className="noc-host-chip">
          <span className="noc-host-label">HOST</span>
          <span className="noc-host-val mono">{window.location.hostname || 'localhost'}</span>
        </div>
      </div>
    </aside>
  );
};
