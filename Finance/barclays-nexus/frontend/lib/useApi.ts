"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { api, ApiError } from "./api";
import { nexusEvents } from "./events";
import type { NexusEvent } from "./types";

interface State<T> {
  data: T | undefined;
  error: ApiError | undefined;
  loading: boolean;
}

/**
 * Fetch JSON from the API. ``path = null`` disables the request.
 * ``live`` decides which realtime events should trigger a (debounced) refetch.
 */
export function useApi<T>(path: string | null, live?: (e: NexusEvent) => boolean) {
  const [state, setState] = useState<State<T>>({ data: undefined, error: undefined, loading: path !== null });
  const [nonce, setNonce] = useState(0);
  const liveRef = useRef(live);

  useEffect(() => {
    liveRef.current = live;
  });

  useEffect(() => {
    if (path === null) return;
    const controller = new AbortController();
    let active = true;
    // Mark loading asynchronously to avoid synchronous setState inside the effect body.
    queueMicrotask(() => active && setState((s) => ({ ...s, loading: true })));
    api<T>(path, { signal: controller.signal })
      .then((data) => active && setState({ data, error: undefined, loading: false }))
      .catch((error: unknown) => {
        if (!active || (error as Error).name === "AbortError") return;
        setState((s) => ({ data: s.data, error: error as ApiError, loading: false }));
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [path, nonce]);

  const refetch = useCallback(() => setNonce((n) => n + 1), []);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const unsubscribe = nexusEvents.subscribe((event) => {
      if (!liveRef.current || !liveRef.current(event)) return;
      clearTimeout(timer);
      timer = setTimeout(() => setNonce((n) => n + 1), 350);
    });
    return () => {
      clearTimeout(timer);
      unsubscribe();
    };
  }, []);

  return { ...state, refetch, setData: (data: T) => setState({ data, error: undefined, loading: false }) };
}

/** Wrap a mutating call with pending/error state. */
export function useMutation() {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<ApiError | undefined>();

  const run = useCallback(async <R,>(fn: () => Promise<R>): Promise<R | undefined> => {
    setPending(true);
    setError(undefined);
    try {
      return await fn();
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError({ status: 0, code: "CLIENT_ERROR", detail: String(err) }));
      return undefined;
    } finally {
      setPending(false);
    }
  }, []);

  return { pending, error, run, reset: () => setError(undefined) };
}
