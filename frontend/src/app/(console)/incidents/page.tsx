import { Suspense } from 'react';

import { IncidentsView } from '@/features/incidents/IncidentsView';

export const metadata = { title: '인시던트 | DriftSight 관측 플랫폼' };

export default function IncidentsPage() {
  return (
    // useSearchParams를 쓰는 Client Component는 Suspense 경계가 필요하다.
    <Suspense>
      <IncidentsView />
    </Suspense>
  );
}
