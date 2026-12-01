'use client';

import { usePathname, useRouter } from 'next/navigation';
import { useCallback, useEffect, useRef, useState } from 'react';

import { ApiError, isSessionError } from './api';

export interface ApiQueryState<T> {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  reload: () => void;
}

/** 로그인 화면으로 보내며 돌아올 경로를 `next`로 넘긴다. */
export function loginPath(next: string | null): string {
  return next && next.startsWith('/') && next !== '/login'
    ? `/login?next=${encodeURIComponent(next)}`
    : '/login';
}

function toApiError(error: unknown): ApiError {
  return error instanceof ApiError
    ? error
    : new ApiError(0, 'CLIENT_ERROR', '화면에서 데이터를 처리하지 못했습니다.');
}

/**
 * 브라우저에서 Console API를 호출하는 조회 훅.
 *
 * - `key`가 바뀌면 다시 조회한다. `pollMs`를 주면 그 주기로 다시 조회한다(api.md 2.3 폴링 30초).
 * - 세션 오류(401)면 로그인 화면으로 이동한다(api.md 1.4).
 */
export function useApiQuery<T>(
  key: string,
  fetcher: () => Promise<T>,
  options: { pollMs?: number; enabled?: boolean } = {},
): ApiQueryState<T> {
  const { pollMs, enabled = true } = options;
  const router = useRouter();
  const pathname = usePathname();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState(enabled);
  const [tick, setTick] = useState(0);
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;

  const reload = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    if (!enabled) {
      setLoading(false);
      return;
    }
    let active = true;
    setLoading(true);
    fetcherRef
      .current()
      .then((result) => {
        if (!active) return;
        setData(result);
        setError(null);
      })
      .catch((err: unknown) => {
        if (!active) return;
        if (isSessionError(err)) {
          router.replace(loginPath(pathname));
          return;
        }
        setError(toApiError(err));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [key, tick, enabled, router, pathname]);

  useEffect(() => {
    if (!pollMs || !enabled) return;
    const id = window.setInterval(reload, pollMs);
    return () => window.clearInterval(id);
  }, [pollMs, enabled, reload]);

  return { data, error, loading, reload };
}
