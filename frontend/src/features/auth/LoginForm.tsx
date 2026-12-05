'use client';

import { useRouter, useSearchParams } from 'next/navigation';
import { type FormEvent, useState } from 'react';

import { api, ApiError } from '@/lib/api';

import type { LoginRequest, Operator } from './types';

// api.md 1.2 — 아이디 3~50자, 비밀번호 12자 이상
const USERNAME_MIN = 3;
const USERNAME_MAX = 50;
const PASSWORD_MIN = 12;

function validate({ username, password }: LoginRequest): string | null {
  if (username.length < USERNAME_MIN || username.length > USERNAME_MAX) {
    return `아이디는 ${USERNAME_MIN}~${USERNAME_MAX}자입니다.`;
  }
  if (password.length < PASSWORD_MIN) return `비밀번호는 ${PASSWORD_MIN}자 이상입니다.`;
  return null;
}

function messageOf(error: unknown): string {
  if (!(error instanceof ApiError)) return '로그인하지 못했습니다.';
  // 아이디 없음과 비밀번호 불일치를 구분하지 않는다(api.md 1.2).
  if (error.status === 401) return '아이디 또는 비밀번호가 올바르지 않습니다.';
  if (error.code === 'LOGIN_ATTEMPTS_EXCEEDED') {
    return '로그인 실패가 반복되어 잠시 잠겼습니다. 10분 뒤 다시 시도해 주세요.';
  }
  return error.message;
}

/** 로그인 뒤 돌아갈 경로. 외부 주소로의 이동은 막는다. */
function nextPath(raw: string | null): string {
  return raw && raw.startsWith('/') && !raw.startsWith('//') && raw !== '/login'
    ? raw
    : '/dashboard';
}

export function LoginForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const body = { username: username.trim(), password };
    const invalid = validate(body);
    if (invalid) {
      setError(invalid);
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      await api.post<Operator>('/auth/login', body);
      router.replace(nextPath(searchParams.get('next')));
    } catch (err: unknown) {
      setError(messageOf(err));
      setSubmitting(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="space-y-4" noValidate>
      <label className="block">
        <span className="text-sm font-medium text-slate-700">아이디</span>
        <input
          name="username"
          autoComplete="username"
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-slate-900 focus:border-blue-500 focus:outline-none"
        />
      </label>
      <label className="block">
        <span className="text-sm font-medium text-slate-700">비밀번호</span>
        <input
          name="password"
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-slate-900 focus:border-blue-500 focus:outline-none"
        />
      </label>
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
      <button
        type="submit"
        disabled={submitting}
        className="w-full rounded-lg bg-slate-900 py-2 font-semibold text-white hover:bg-slate-700 disabled:opacity-60"
      >
        {submitting ? '로그인 중…' : '로그인'}
      </button>
    </form>
  );
}
