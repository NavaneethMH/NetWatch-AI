import { useCallback, useEffect, useRef, useState } from 'react';
import { apiFetch } from '../utils/api';
import { sessionEvents } from '../utils/auth';
import { describeLoadError, readJsonOrThrow } from '../utils/loadError';
import type { LoadError } from '../utils/loadError';

interface Loaded<T> {
  path: string;
  data: T | null;
  error: LoadError | null;
}

export interface ApiData<T> {
  /** The last good answer. After the path changes it is the old one while `isOutdated` is true. */
  data: T | null;
  /** True while `data` still belongs to the previous path, e.g. another filter. */
  isOutdated: boolean;
  /** Set when the last load failed. `data` may still hold an earlier answer for the same path. */
  error: LoadError | null;
  /** True for the first load of a path and for `refresh`, not for background refreshes. */
  isLoading: boolean;
  refresh: () => void;
  /** Change the loaded data in place, e.g. after an action returned the new version. */
  update: (change: (data: T) => T) => void;
}

/**
 * Loads `path`, and again every `refreshMs` when given. Pass null to load nothing.
 *
 * Only the newest request can change what is shown: a slow answer for an earlier
 * filter never replaces a later one. Background refreshes never overlap.
 */
export function useApiData<T>(path: string | null, subject: string, refreshMs?: number): ApiData<T> {
  const [loaded, setLoaded] = useState<Loaded<T> | null>(null);
  const [isRefreshing, setIsRefreshing] = useState(false);
  const refreshRef = useRef<() => void>(() => {});

  useEffect(() => {
    if (path === null) return;
    let current: AbortController | null = null;

    const load = async () => {
      current?.abort();
      const request = new AbortController();
      current = request;
      let next: (prev: Loaded<T> | null) => Loaded<T>;
      try {
        const data = await readJsonOrThrow<T>(await apiFetch(path, { signal: request.signal }));
        next = () => ({ path, data, error: null });
      } catch (err) {
        const error = describeLoadError(err, subject);
        // Signed out means no longer allowed to see it, so nothing is kept then.
        next = prev => ({ path, data: prev?.path === path && !error.needsSignIn ? prev.data : null, error });
      }
      if (current !== request) return; // replaced, or the page has moved on
      current = null;
      setLoaded(next);
      setIsRefreshing(false);
    };

    void load();
    refreshRef.current = () => {
      setIsRefreshing(true);
      void load();
    };
    const onSessionChange = () => void load();
    sessionEvents.addEventListener('change', onSessionChange);
    const timer = refreshMs ? setInterval(() => { if (!current) void load(); }, refreshMs) : undefined;
    return () => {
      clearInterval(timer);
      sessionEvents.removeEventListener('change', onSessionChange);
      refreshRef.current = () => {};
      const pending = current;
      current = null;
      pending?.abort();
    };
  }, [path, subject, refreshMs]);

  const refresh = useCallback(() => refreshRef.current(), []);
  const update = useCallback((change: (data: T) => T) => {
    setLoaded(prev => (prev && prev.data !== null ? { ...prev, data: change(prev.data) } : prev));
  }, []);

  return {
    data: loaded?.data ?? null,
    isOutdated: loaded !== null && loaded.path !== path,
    error: loaded !== null && loaded.path === path ? loaded.error : null,
    isLoading: path !== null && (loaded?.path !== path || isRefreshing),
    refresh,
    update,
  };
}
