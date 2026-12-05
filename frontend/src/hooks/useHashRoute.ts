import { useCallback, useEffect, useState } from 'react';
import type { ActivePage } from '../types/telemetry';

/** Pages reachable from the navigation, in sidebar order. */
export const PAGES: readonly ActivePage[] = [
  'overview',
  'network',
  'interfaces',
  'connections',
  'protocols',
  'history',
  'alerts',
  'devices',
  'security',
];

export const PAGE_TITLES: Record<ActivePage, string> = {
  overview: 'Overview',
  network: 'Network',
  interfaces: 'Interfaces',
  connections: 'Connections',
  protocols: 'Protocols',
  history: 'History',
  alerts: 'Alerts',
  devices: 'Devices',
  security: 'Security',
  insights: 'Insights',
};

export function pageHref(page: ActivePage): string {
  return `#/${page}`;
}

function pageFromHash(hash: string): ActivePage {
  const slug = hash.replace(/^#\/?/, '').split(/[?/]/)[0].toLowerCase();
  return (PAGES as readonly string[]).includes(slug) ? (slug as ActivePage) : 'overview';
}

/**
 * Keeps the current page in the URL hash (`#/devices`), so refresh, bookmarks,
 * shared links, and the browser's back/forward buttons all work. Hash routing
 * needs no server configuration, which suits the Vite dev server and any
 * static host.
 */
export function useHashRoute(): [ActivePage, (page: ActivePage) => void] {
  const [page, setPage] = useState<ActivePage>(() => pageFromHash(window.location.hash));

  useEffect(() => {
    const onHashChange = () => setPage(pageFromHash(window.location.hash));
    window.addEventListener('hashchange', onHashChange);
    return () => window.removeEventListener('hashchange', onHashChange);
  }, []);

  useEffect(() => {
    document.title = page === 'overview' ? 'NetWatch AI' : `${PAGE_TITLES[page]} | NetWatch AI`;
  }, [page]);

  const navigate = useCallback((next: ActivePage) => {
    const href = pageHref(next);
    if (window.location.hash !== href) window.location.hash = href;
  }, []);

  return [page, navigate];
}
