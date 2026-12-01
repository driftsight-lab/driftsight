import { Suspense } from 'react';

import { TracesView } from '@/features/traces/TracesView';

export const metadata = { title: '요청 트레이스 | DriftSight 관측 플랫폼' };

export default function TracesPage() {
  return (
    // useSearchParams를 쓰는 Client Component는 Suspense 경계가 필요하다.
    <Suspense>
      <TracesView />
    </Suspense>
  );
}
