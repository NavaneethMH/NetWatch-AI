/** A failed data load, described for people rather than as a raw HTTP code. */
export interface LoadError {
  /** True when signing in would fix it (401). */
  needsSignIn: boolean;
  title: string;
  body: string;
  /** Technical detail for "Copy error details". */
  details: string;
}

export class HttpError extends Error {
  status: number;
  url: string;
  constructor(status: number, url: string) {
    super(`${url} answered ${status}`);
    this.status = status;
    this.url = url;
  }
}

/** True when a request was given up on. The backend may still have carried it out. */
export const isTimeout = (err: unknown) => err instanceof DOMException && err.name === 'TimeoutError';

/** Parse a JSON response, throwing HttpError for non-OK answers. */
export async function readJsonOrThrow<T>(res: Response): Promise<T> {
  if (!res.ok) throw new HttpError(res.status, res.url);
  return res.json() as Promise<T>;
}

/**
 * Turn a failed load into copy that says what happened and what to do next.
 * `subject` names the data, e.g. "alerts" or "connections".
 */
export function describeLoadError(err: unknown, subject: string): LoadError {
  const details = err instanceof Error ? err.message : String(err);
  if (err instanceof HttpError) {
    if (err.status === 401) {
      return {
        needsSignIn: true,
        title: `Sign in to see ${subject}`,
        body: `This data is only shown to signed-in operators. Sign in with the operator key to load it.`,
        details,
      };
    }
    if (err.status === 429) {
      return {
        needsSignIn: false,
        title: `Too many requests for ${subject}`,
        body: 'The backend is limiting requests. Wait a few seconds, then try again.',
        details,
      };
    }
    return {
      needsSignIn: false,
      title: `Couldn't load ${subject}`,
      body: 'The backend returned an error. Try again; if it keeps failing, check the backend log.',
      details,
    };
  }
  if (isTimeout(err)) {
    return {
      needsSignIn: false,
      title: `The backend took too long to send ${subject}`,
      body: 'It is running but not answering in time. Try again in a moment.',
      details,
    };
  }
  return {
    needsSignIn: false,
    title: `Can't reach the backend`,
    body: `${subject[0].toUpperCase()}${subject.slice(1)} can't load until the backend is running. Start it, then try again.`,
    details,
  };
}
