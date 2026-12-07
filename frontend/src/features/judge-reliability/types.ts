// docs/specs/api.md > 8.2 채점자 신뢰도 조회 응답(data)
// - 비율 필드는 계산할 수 없으면 null이다.
// - 결과가 없으면 sampleCount: 0, runId·지표 null, disagreements []다.

export type Verdict = 'A' | 'B' | 'tie';

export interface ConfusionMatrix {
  labels: Verdict[];
  rows: 'human';
  cols: 'judge';
  /** matrix[사람 판정][채점자 판정] 건수 */
  matrix: number[][];
}

export interface Disagreement {
  questionId: number;
  modelA: string;
  modelB: string;
  turn: number;
  human: Verdict;
  judge: Verdict;
  /** 두 답변 순서를 바꿔 다시 채점한 판정 */
  judgeSwapped: Verdict;
  reason: string;
}

export interface JudgeReliability {
  runId: string | null;
  judgeKey: string | null;
  sampleCount: number;
  agreementRate: number | null;
  agreementRateWithTies: number | null;
  cohensKappa: number | null;
  humanAgreementRate: number | null;
  positionBias: { swapConsistency: number | null };
  lengthBias: { longerWinRate: number | null };
  confusionMatrix: ConfusionMatrix | null;
  disagreements: Disagreement[];
}
