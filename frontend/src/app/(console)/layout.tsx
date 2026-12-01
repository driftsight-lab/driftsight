import type { ReactNode } from 'react';

import { ConsoleShell } from '@/components/ConsoleShell';

/** 로그인이 필요한 콘솔 화면 묶음. 루트 레이아웃은 그대로 두고 여기서 공통 틀을 씌운다. */
export default function ConsoleLayout({ children }: { children: ReactNode }) {
  return <ConsoleShell>{children}</ConsoleShell>;
}
