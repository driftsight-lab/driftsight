import { Suspense } from 'react';

import { LoginForm } from '@/features/auth/LoginForm';

export const metadata = { title: '로그인 | DriftSight 관측 플랫폼' };

export default function LoginPage() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-100 px-4">
      <section className="w-full max-w-sm rounded-xl border border-slate-200 bg-white p-8 shadow-sm">
        <h1 className="text-xl font-bold text-slate-900">LLM 품질 관제 콘솔</h1>
        <p className="mt-1 text-sm text-slate-500">운영자 계정으로 로그인하세요.</p>
        <div className="mt-6">
          {/* useSearchParams를 쓰는 Client Component는 Suspense 경계가 필요하다. */}
          <Suspense>
            <LoginForm />
          </Suspense>
        </div>
      </section>
    </main>
  );
}
