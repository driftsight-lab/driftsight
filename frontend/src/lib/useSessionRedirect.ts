'use client';

import { usePathname, useRouter } from 'next/navigation';
import { useCallback } from 'react';

import { isSessionError } from './api';
import { loginPath } from './useApiQuery';

/**
 * 쓰기 요청의 세션 오류를 조회 훅(`useApiQuery`)과 같은 규칙으로 처리한다.
 *
 * - 401(`UNAUTHORIZED`·`SESSION_EXPIRED`·`SESSION_REVOKED`)이면 지금 경로를 `next`로 넘기며
 *   로그인 화면으로 이동하고 `true`를 돌려준다(api.md 0.5, 1.4). 폼은 오류 표시를 건너뛴다.
 * - 그 밖의 오류는 `false` — 폼이 직접 표시한다.
 */
export function useSessionRedirect(): (error: unknown) => boolean {
  const router = useRouter();
  const pathname = usePathname();
  return useCallback(
    (error: unknown) => {
      if (!isSessionError(error)) return false;
      router.replace(loginPath(pathname));
      return true;
    },
    [router, pathname],
  );
}
