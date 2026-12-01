/** 로그인 응답·현재 사용자 — api.md 1.2 · 1.4. */
export interface Operator {
  userId: string;
  username: string;
  displayName: string | null;
  expiresAt: string;
}

export interface LoginRequest {
  username: string;
  password: string;
}
