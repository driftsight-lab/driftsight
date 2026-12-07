'use client';

import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { type ReactNode, useState } from 'react';

import type { Operator } from '@/features/auth/types';
import { api } from '@/lib/api';
import { useApiQuery } from '@/lib/useApiQuery';

interface NavItem {
  label: string;
  href: string | null; // null = 아직 화면이 없음
}

// 화면 목록은 docs/ui/README.md > 화면 목록 순서를 따른다.
const NAV_ITEMS: NavItem[] = [
  { label: '대시보드', href: '/dashboard' },
  { label: '요청 트레이스', href: '/traces' },
  { label: '버전 A/B 비교', href: '/ab-compare' },
  { label: '인시던트', href: '/incidents' },
  { label: '채점자 신뢰도', href: null },
  { label: '검사 라우팅 정책', href: '/routing-policy' },
  { label: '알림 설정', href: '/alert-settings' },
];

function isActive(pathname: string, href: string): boolean {
  return pathname === href || pathname.startsWith(`${href}/`);
}

/**
 * 로그인 후 화면의 공통 틀(상단 바·메뉴·로그아웃).
 * 진입 시 현재 사용자를 확인하고, 세션이 없으면 로그인으로 보낸다(api.md 1.4).
 */
export function ConsoleShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const me = useApiQuery<Operator>('auth/me', () => api.get<Operator>('/auth/me'));
  const [loggingOut, setLoggingOut] = useState(false);

  async function logout() {
    setLoggingOut(true);
    try {
      await api.post<null>('/auth/logout');
    } catch {
      // 이미 만료된 세션이어도 로그인 화면으로 보낸다.
    }
    router.replace('/login');
  }

  return (
    <div className="flex min-h-screen flex-col bg-slate-50">
      <header className="flex items-center justify-between bg-slate-900 px-6 py-3 text-white">
        <Link href="/dashboard" className="text-lg font-bold">
          LLM 품질 관제 콘솔
        </Link>
        {me.data && (
          <div className="flex items-center gap-4 text-sm">
            <span className="text-slate-300">{me.data.displayName ?? me.data.username}</span>
            <button
              type="button"
              onClick={logout}
              disabled={loggingOut}
              className="rounded border border-slate-600 px-3 py-1 hover:bg-slate-800 disabled:opacity-60"
            >
              로그아웃
            </button>
          </div>
        )}
      </header>
      <div className="flex flex-1">
        <nav className="w-52 shrink-0 border-r border-slate-200 bg-white p-3">
          <ul className="space-y-1">
            {NAV_ITEMS.map((item) => (
              <li key={item.label}>
                {item.href ? (
                  <Link
                    href={item.href}
                    className={`block rounded-lg px-3 py-2 text-sm ${
                      isActive(pathname, item.href)
                        ? 'bg-blue-100 font-semibold text-blue-700'
                        : 'text-slate-700 hover:bg-slate-100'
                    }`}
                  >
                    {item.label}
                  </Link>
                ) : (
                  <span
                    className="block cursor-not-allowed px-3 py-2 text-sm text-slate-400"
                    title="준비 중인 화면입니다"
                  >
                    {item.label}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </nav>
        <main className="min-w-0 flex-1 p-6">
          {me.data ? (
            children
          ) : me.error ? (
            <p className="text-sm text-red-600">{me.error.message}</p>
          ) : (
            <p className="text-sm text-slate-500">불러오는 중…</p>
          )}
        </main>
      </div>
    </div>
  );
}
