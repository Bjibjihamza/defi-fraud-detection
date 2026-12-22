import { useEffect, useRef, useState } from 'react';
import type { Resource } from '../../api/client';
import { labApi } from './api';
import type { LabRequest, Run } from './api';

export function useLabResource<T>(
  read: ((signal: AbortSignal) => Promise<T>) | null, interval = 5000,
): Resource<T> {
  const [result, setResult] = useState<{ source: typeof read; resource: Resource<T> }>({
    source: null, resource: {},
  });
  useEffect(() => {
    if (!read) return;
    const controller = new AbortController();
    let timer: number;
    async function poll() {
      try {
        const data = await read!(controller.signal);
        if (!controller.signal.aborted) setResult({ source: read, resource: { data } });
      } catch (error) {
        if (!controller.signal.aborted) {
          const message = error instanceof Error ? error.message : 'The Lab request failed.';
          setResult((previous) => ({
            source: read,
            resource: { data: previous.source === read ? previous.resource.data : undefined, error: message },
          }));
        }
      }
      if (!controller.signal.aborted) timer = window.setTimeout(poll, interval);
    }
    void poll();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, [read, interval]);
  return result.source === read ? result.resource : {};
}

export function useLabSubmission(onAccepted: (run: Run) => void) {
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const inFlight = useRef(false);
  const last = useRef<{ body: string; key: string } | null>(null);

  async function submit(request: LabRequest) {
    if (inFlight.current) return;
    const body = JSON.stringify(request);
    const key = last.current?.body === body ? last.current.key : crypto.randomUUID();
    last.current = { body, key };
    inFlight.current = true;
    setSending(true);
    setError('');
    try {
      const run = await labApi.submit(request, key);
      last.current = null;
      onAccepted(run);
    } catch (problem) {
      setError(problem instanceof Error ? problem.message : 'The submission could not be verified.');
    } finally {
      inFlight.current = false;
      setSending(false);
    }
  }
  return { submit, sending, error };
}
