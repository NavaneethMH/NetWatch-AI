import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { json, mockApi, requestsTo } from '../test/helpers';
import { useApiData } from './useApiData';

interface Answer { value: number }

describe('useApiData', () => {
  it('loads data and reports progress', async () => {
    mockApi({ '/api/a': json({ value: 1 }) });
    const { result } = renderHook(() => useApiData<Answer>('/api/a', 'things'));
    expect(result.current).toMatchObject({ data: null, error: null, isLoading: true });
    await waitFor(() => expect(result.current.isLoading).toBe(false));
    expect(result.current.data).toEqual({ value: 1 });
  });

  it.each([
    [401, 'Sign in to see things', true],
    [429, 'Too many requests for things', false],
    [500, "Couldn't load things", false],
  ])('explains a %i answer', async (status, title, needsSignIn) => {
    mockApi({ '/api/a': json({}, status) });
    const { result } = renderHook(() => useApiData<Answer>('/api/a', 'things'));
    await waitFor(() => expect(result.current.error).not.toBeNull());
    expect(result.current.error).toMatchObject({ title, needsSignIn });
    expect(result.current.data).toBeNull();
  });

  it('gives up on a backend that never answers', async () => {
    vi.spyOn(AbortSignal, 'timeout').mockImplementation(() => {
      const controller = new AbortController();
      setTimeout(() => controller.abort(new DOMException('timed out', 'TimeoutError')), 10);
      return controller.signal;
    });
    mockApi({ '/api/a': () => new Promise<Response>(() => {}) });
    const { result } = renderHook(() => useApiData<Answer>('/api/a', 'things'));
    await waitFor(() => expect(result.current.error?.title).toBe('The backend took too long to send things'));
    expect(result.current.isLoading).toBe(false);
  });

  it('never lets a slow answer for an old filter replace the new one', async () => {
    let finishOld: (r: Response) => void = () => {};
    mockApi({
      '/api/old': () => new Promise<Response>(resolve => { finishOld = resolve; }),
      '/api/new': json({ value: 2 }),
    });
    const { result, rerender } = renderHook(({ path }) => useApiData<Answer>(path, 'things'), {
      initialProps: { path: '/api/old' },
    });
    rerender({ path: '/api/new' });
    await waitFor(() => expect(result.current.data).toEqual({ value: 2 }));
    await act(async () => finishOld(json({ value: 1 })));
    expect(result.current.data).toEqual({ value: 2 });
    expect(result.current.error).toBeNull();
  });

  it('keeps the last good data when a refresh fails, and recovers', async () => {
    const routes: Record<string, Response> = { '/api/a': json({ value: 1 }) };
    mockApi(routes);
    const { result } = renderHook(() => useApiData<Answer>('/api/a', 'things'));
    await waitFor(() => expect(result.current.data).toEqual({ value: 1 }));
    routes['/api/a'] = json({}, 500);
    act(() => result.current.refresh());
    expect(result.current.isLoading).toBe(true);
    await waitFor(() => expect(result.current.error).not.toBeNull());
    expect(result.current.data).toEqual({ value: 1 });
    routes['/api/a'] = json({ value: 3 });
    act(() => result.current.refresh());
    await waitFor(() => expect(result.current.data).toEqual({ value: 3 }));
    expect(result.current.error).toBeNull();
  });

  it('does not show data for another path when the new one fails', async () => {
    mockApi({ '/api/a': json({ value: 1 }), '/api/b': json({}, 500) });
    const { result, rerender } = renderHook(({ path }) => useApiData<Answer>(path, 'things'), {
      initialProps: { path: '/api/a' },
    });
    await waitFor(() => expect(result.current.data).toEqual({ value: 1 }));
    rerender({ path: '/api/b' });
    await waitFor(() => expect(result.current.error).not.toBeNull());
    expect(result.current.data).toBeNull();
  });

  it('refreshes on a timer without overlapping, and stops on unmount', async () => {
    vi.useFakeTimers();
    const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
    let finish: (r: Response) => void = () => {};
    const api = mockApi({ '/api/a': () => new Promise<Response>(resolve => { finish = resolve; }) });
    const { result, unmount } = renderHook(() => useApiData<Answer>('/api/a', 'things', 1000));
    await advance(3500);
    expect(requestsTo(api, '/api/a')).toHaveLength(1);
    finish(json({ value: 1 }));
    await advance(600);
    expect(result.current.data).toEqual({ value: 1 });
    expect(requestsTo(api, '/api/a')).toHaveLength(2);
    expect(result.current.isLoading).toBe(false); // background refreshes are silent
    unmount();
    await advance(10_000);
    expect(requestsTo(api, '/api/a')).toHaveLength(2);
  });

  it('loads nothing for a null path', async () => {
    const api = mockApi({});
    const { result } = renderHook(() => useApiData<Answer>(null, 'things'));
    await act(async () => {});
    expect(api).not.toHaveBeenCalled();
    expect(result.current.isLoading).toBe(false);
  });
});
