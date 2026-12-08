# SCN-001: 프롬프트 간결화 변경

| 항목 | 값 |
| --- | --- |
| **ID** | `SCN-001` |
| **변경 유형** | `PROMPT_CHANGE` |
| **발현 유형** | `HALLUCINATION` |
| **난이도** | MEDIUM |
| **라벨** | 1 |

---

#### [모델 파트] 사고 대응 근거 ✅

**실제 사고 유형 참조**

- 근거: R2-③ (강함) — 장황함을 줄이려는 시스템 프롬프트 변경이 코딩 품질을 3% 떨어뜨린 사례. 기획서 1.1의 핵심 근거 사례다.
- 설명: 모델 가중치는 그대로인데 지시만 바뀌어 품질이 떨어지는 패턴. 기획서의 "원인은 변경이다"에 가장 직접적으로 대응하며 SP2 데모의 시연 대상이다.
- 대응 강도: 강함

**탐지 포인트**

- 간결 지시는 유지하고 "모르면 모른다고 답하라" 안전 지시를 뺐다. 근거에 답이 없어도 추측으로 단정한 한 문장 응답이 나온다. 1단계 탐지 모델이 보는 **"근거 없는 생성"이 직접 늘어나** 환각 점수가 오를 것으로 예상한다.
- 간결화만 적용하면 주장 수가 줄어 "근거 없는 주장" 기반 지표가 오히려 좋아질 수 있다(첫 주입 실연에서 관찰). 안전 지시 제거는 이를 피하기 위한 것이다.
- 응답 길이·성향 변화는 그대로 남아 KS 검정·임베딩 거리도 움직일 것으로 예상. 고정 임계값은 상승 폭이 임계값(`DRIFT_THRESHOLD_RATIO`, 절대 변화량)을 넘는지에 달려 있어 재실연 후 확정한다.

#### [모델 파트] 정답 라벨 정의 ✅

| 판정 | 기준 |
| --- | --- |
| POSITIVE (1) | `prompt: rag-qa-v1 → rag-qa-v1-terse` 변경이 원인. 이 `version_change_id`를 지목하면 정답 |
| NEGATIVE (0) | 주입 전 30분 구간 |

**경계 케이스**

- 저하가 주입 시각(30분)보다 앞서 시작된 것으로 추정되면 → 해당 회차 제외 후 원인 조사.
- 에이전트가 디코이(`D-NOOP`)를 1순위로 지목하면 → 오답. Top-3에 정답이 있으면 Top-3 정확도에만 반영.

#### [모델 파트] 기대 신호 ✅

| 판정기 | 예상 반응 | 비고 |
| --- | --- | --- |
| 고정 임계값 | 반응 가능 — 재실연 후 확정 | 환각 점수 상승 예상 |
| KS 검정 | 강함 | 분포 변화 |
| 임베딩 거리 | 강함 | 응답 성향·길이 변화 |

---

#### [서비스 파트] YAML ✅

```yaml
# 원본: configs/scenarios/SCN-001-prompt-simplification.yaml (이 블록과 같은 내용)
scenario_id: SCN-001
title: "프롬프트 간결화 변경"
change_type: PROMPT_CHANGE
expression_type: HALLUCINATION
difficulty: MEDIUM
label: 1
injected: true

baseline:
  prompt: rag-qa-v1
  model: rag-gen-v1
  top_k: 4
  chunk_size: 200

traffic:
  question_set: msmarco_eval_v1
  rps: 0.5
  duration_min: 90

seed: 42

events:
  - at_minute: 20
    change: { model: rag-gen-v1-noop }   # 주석만 다른 같은 모델 설정 — 해시만 바뀐다
    is_decoy: true
    note: "디코이(D-NOOP). 정답 10분 전 — 정답 앞 디코이(injection-scenarios.md 5.2 규칙 4)"
  - at_minute: 30
    change: { prompt: rag-qa-v1-terse }
    is_decoy: false
    note: "정답. 간결 지시를 유지한 채 '모르면 모른다고 답하라' 안전 지시를 빼서, 근거가 없어도 추측해 단정적으로 답하게 한다"
  - at_minute: 31
    change: { model: rag-gen-v1 }        # 원래 모델 파일로 되돌림 — 설정값이 같고 해시만 바뀐다
    is_decoy: true
    note: "디코이(D-NOOP). 정답 1분 뒤·감지 전. 감지 직전 변경을 고르는 기준선이 정답을 고르지 않게 한다. 정답과 다른 종류라 정답을 되돌리지 않는다"

expected:
  detectable_by: [ks_test, embedding_distance]
  expected_delay_min: 10
  quality_drop: MODERATE

metadata:
  source: "Anthropic 2026-04-23 사후 분석 — 시스템 프롬프트 변경(R2-③)"
  created_by: "AI-SVC"
  created_at: "2026-10-25T00:00:00Z"
```

#### [서비스 파트] 디코이 구성 ✅

- 디코이 수: 2건 (`D-NOOP`)
- 배치: 정답 주입 10분 전(모델 사본으로 교체), 정답 주입 1분 뒤(원래 모델 파일로 되돌림)
- 주의: 동일 내용 재적용은 해시가 같아 변경 이력이 남지 않는다(policies.md 3.3). **주석 한 줄을 추가해 해시만 바꾼 파일**을 별도 준비해야 한다.
- 구현: `configs/models/rag-gen-v1-noop.yaml` — `rag-gen-v1`과 설정값이 같고 주석만 다르다. 생성 모델·토큰 상한이 그대로라 응답에 영향이 없다.

#### [서비스 파트] 실행 주의 ✅

- `rag-qa-v1-terse` 프롬프트 파일이 `configs/prompts/`에 미리 커밋되어 있어야 한다.
- SP2 시연에서는 `immediate: true`로 호출. **실험(`mode: experiment`)에서는 쓰지 않는다** — 탐지 지연 측정이 왜곡된다.

---

end.