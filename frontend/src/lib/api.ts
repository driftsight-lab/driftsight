/**
 * Console API 클라이언트 — api.md > 0. 공통 규약.
 *
 * - 기본 경로는 `/api/v1`이다. `next.config.ts` rewrite가 console API로 넘긴다(ADR-018).
 * - 세션은 httpOnly 쿠키라 브라우저가 자동으로 보낸다. 프론트는 저장 로직을 만들지 않는다(api.md 1.2).
 * - 성공 응답 `{success, message, data}`에서 `data`만 돌려준다. 실패는 `ApiError`로 던진다.
 */
const BASE_URL = process.env.NEXT_PUBLIC_API_URL ?? '/api/v1';

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

/** 세션 없음·만료·폐기(401) — 화면은 로그인으로 이동한다(api.md 1.4). */
export function isSessionError(error: unknown): boolean {
  return error instanceof ApiError && error.status === 401;
}

export type QueryValue = string | number | boolean | null | undefined;

/** 값이 없는 키는 빼고 쿼리 문자열을 만든다. */
export function buildQuery(params: Record<string, QueryValue>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === '') continue;
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : '';
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null;
}

function errorOf(body: unknown): { code: string; message: string } | null {
  if (!isRecord(body) || !isRecord(body.error)) return null;
  const { code, message } = body.error;
  if (typeof code !== 'string' || typeof message !== 'string') return null;
  return { code, message };
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${BASE_URL}${path}`, {
      credentials: 'include',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      ...init,
    });
  } catch {
    throw new ApiError(0, 'NETWORK_ERROR', '서버에 연결할 수 없습니다.');
  }

  const body: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    const error = errorOf(body);
    throw new ApiError(
      res.status,
      error?.code ?? 'INTERNAL_ERROR',
      error?.message ?? `요청을 처리하지 못했습니다. (${res.status})`,
    );
  }
  if (!isRecord(body) || body.success !== true || !('data' in body)) {
    throw new ApiError(res.status, 'INVALID_RESPONSE', '응답 형식이 올바르지 않습니다.');
  }
  // 응답 형식은 api.md 각 절의 타입과 맞춘다. 런타임 검증은 하지 않는다.
  return body.data as T;
}

export const api = {
  get: <T>(path: string, params?: Record<string, QueryValue>) =>
    request<T>(`${path}${params ? buildQuery(params) : ''}`),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, {
      method: 'POST',
      body: body === undefined ? undefined : JSON.stringify(body),
    }),
  put: <T>(path: string, body: unknown) =>
    request<T>(path, { method: 'PUT', body: JSON.stringify(body) }),
  patch: <T>(path: string, body: unknown) =>
    request<T>(path, { method: 'PATCH', body: JSON.stringify(body) }),
};
