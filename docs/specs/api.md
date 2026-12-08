# API 명세서

> **최종 수정**: 2026-10-26

---

## 0. 공통 규약

### 0.1 기본 규칙

| 항목 | 값 |
| --- | --- |
| Base URL | Console API `/api/v1` · Ingest API `/internal/v1` (내부 네트워크 전용) |
| 인증 방식 | **세션 쿠키**(`session=<token>`, httpOnly·Secure·SameSite=Lax). 서버가 `sessions` 테이블에서 직접 검증한다. **JWT·Bearer 토큰을 쓰지 않는다**(ADR-017) |
| 요청 추적 ID | 서버가 요청마다 `X-Request-Id`를 생성하여 응답 헤더에 포함한다. 500 응답의 서버 로그와 대조하는 유일한 수단이다 |
| Content-Type | `application/json; charset=UTF-8` |
| 경로 규칙 | 리소스는 영문 소문자 복수형, 여러 단어는 `kebab-case` (`/routing-policy`, `/judge-reliability`) |
| 날짜·시각 | **UTC 기준 ISO 8601**(`2026-11-18T09:15:30Z`). DB는 `TIMESTAMPTZ`, 표시 변환은 프론트엔드가 한다(erd.md 1장) |
| 페이지네이션 | `?page=0&size=20&sort=field,desc` (`page` 0부터, `size` 기본 20·최대 100) |
| 검색 파라미터 | 검색어는 `keyword`, 기간 필터는 `from`·`to`(ISO 8601), 그 외는 의미가 드러나는 이름 |
| JSON 네이밍 | `camelCase` (DB는 `snake_case` — 변환은 서버가 한다) |
| 버전 정책 | 호환되지 않는 변경이 있을 때만 새 버전 추가. SP3 종료까지는 `v1` 고정 |
| CORS | **설정하지 않는다.** 콘솔과 API가 같은 출처에 배포되므로 교차 출처 요청이 발생하지 않는다(ADR-018) |

### 0.2 식별자(ID) 규칙

| 항목 | 규칙 |
| --- | --- |
| 생성 방식 | 외부 노출 리소스는 **UUID v4**(`incidentId`, `runId`, `userId`), 트레이스는 **OpenTelemetry trace id**(hex 32자리), 내부 리소스는 **BIGINT 시퀀스** |
| 타입 | UUID·trace id는 `string`, BIGINT 계열은 `number` |
| 외부 노출 | `traceId`·`incidentId`·`runId`는 응답에 노출한다. `versionId`·`changeId`·`windowId`는 숫자를 그대로 노출하되 **로그인 뒤에서만 접근 가능**하므로 순번 노출 위험을 허용한다. `traces.id`(내부 PK)·`sessions.id`는 **노출하지 않는다** |
| trace id 포맷 | 소문자 hex 32자리 (`^[0-9a-f]{32}$`) |
| 시나리오 ID | `SCN-{3자리 숫자}` (예: `SCN-001`). 파일명·API 파라미터·`injection_runs.scenario_id`가 모두 동일한 문자열을 쓴다 |

### 0.3 공통 요청 헤더

| 헤더 | 필수 | 설명 |
| --- | --- | --- |
| `Cookie: session=<token>` | 인증 필요 API | 로그인 시 서버가 발급. 클라이언트가 직접 설정하지 않는다 |
| `Idempotency-Key` | 해당 API | UUID v4. 중복 처리 방지. 유효 시간 60초. 현재는 `POST /injections`에만 적용 |
| `X-Client-Channel` | 선택 | `WEB`만 사용 |
| `X-Ingest-Source` | Ingest API 필수 | `collector` 고정. 내부 호출 식별용 |

```json
// 단건 조회 성공
{
  "success": true,
  "message": null,
  "data": {}
}

// 작업 성공 
{
  "success": true,
  "message": "{완료 안내}",
  "data": {}
}

// 실패
{
  "success": false,
  "error": {
    "code": "ERROR_CODE",
    "message": "{사용자 메시지}",
    "details": []
  }
}

// 검증 실패
{
  "success": false,
  "error": {
    "code": "INVALID_REQUEST",
    "message": "입력값을 확인해 주세요.",
    "details": [
      { "field": "threshold", "reason": "0.0 이상 1.0 이하여야 합니다." }
    ]
  }
}
```

**페이징 응답 표준** 

```json
{
  "content": [],
  "page": 0,
  "size": 20,
  "totalElements": 0,
  "hasNext": false
}
```

**컨트롤러 응답 규약** 

| 상황 | HTTP Status | 비고 |
| --- | --- | --- |
| 단건 조회 성공 | `200` | `data`에 도메인 객체 |
| 생성 성공 | `201` | `data`에 생성된 리소스 |
| 수정 성공 | `200` | `data`에 변경된 리소스 |
| 삭제 성공 | `204` | 응답 바디 없음 — 현재 삭제 엔드포인트는 없다 |
| 비동기 수락 | `202` | `data`에 진행 조회용 식별자 |
| 클라이언트 오류 | `400` `401` `403` `404` `409` `422` `429` | `success: false` |
| 서버·외부 오류 | `500` `502` `503` | `success: false` |

에러 응답에 내부 예외 메시지·SQL을 노출하지 않는다. 트레이스 본문에 사용자 데이터가 섞여 있을 수 있기 때문이다(policies.md 6.3).

### 0.5 에러 코드 표

| 에러 코드 | HTTP Status | 설명 |
| --- | --- | --- |
| `INVALID_REQUEST` | 400 | 입력 검증 실패 |
| `INVALID_TIME_RANGE` | 400 | `from > to`이거나 조회 기간 90일 초과 |
| `UNAUTHORIZED` | 401 | 세션 쿠키 없음 또는 검증 실패 |
| `SESSION_EXPIRED` | 401 | 세션 만료 → 프론트는 로그인 화면으로 이동 |
| `SESSION_REVOKED` | 401 | 강제 로그아웃된 세션 |
| `FORBIDDEN` | 403 | 인증됐으나 접근 불가 — 내부 전용 경로를 외부에서 호출 |
| `NOT_FOUND` | 404 | 리소스 없음 |
| `TRACE_NOT_FOUND` | 404 | 해당 `traceId`의 트레이스 없음 |
| `INCIDENT_NOT_FOUND` | 404 | 해당 `incidentId`의 인시던트 없음 |
| `VERSION_NOT_FOUND` | 404 | 해당 `versionId`의 버전 없음 |
| `CONFLICT` | 409 | 상태 충돌 |
| `INCIDENT_ALREADY_CLOSED` | 409 | 이미 `RESOLVED`·`DISMISSED`인 인시던트 상태 변경 시도 |
| `INJECTION_ALREADY_RUNNING` | 409 | 이미 실행 중인 주입 실험이 있음 |
| `DUPLICATE_TRACE` | 409 | 이미 수집된 `traceId` (Ingest, 멱등 처리) |
| `UNPROCESSABLE` | 422 | 처리 불가 입력 |
| `INVALID_ROUTING_POLICY` | 422 | τ·r이 0.0~1.0 범위를 벗어남 |
| `INVALID_NOTIFICATION_SETTINGS` | 422 | 알림 채널·임계값·쿨다운이 허용 범위를 벗어남 |
| `SCENARIO_NOT_FOUND` | 422 | 요청한 시나리오 정의 파일 없음 |
| `INJECTION_RUN_NOT_FOUND` | 404 | 해당 `runId`의 주입 실험 회차 없음 |
| `LOGIN_ATTEMPTS_EXCEEDED` | 429 | 로그인 실패 5회 → 10분 잠금 (policies.md 1.1) |
| `RATE_LIMITED` | 429 | 요청 한도 초과 (`Retry-After` 헤더 전달) |
| `INTERNAL_ERROR` | 500 | 서버 내부 오류 |
| `EXTERNAL_API_ERROR` | 502 | 외부 API 호출 실패 (LLM·Slack) |
| `EXTERNAL_API_UNAVAILABLE` | 503 | 외부 API 다운·타임아웃 |
| `BUDGET_EXCEEDED` | 503 | LLM 지출 한도 도달 — 2단계 채점 중단 상태 |
| `INJECTION_UNAVAILABLE` | 503 | 주입 실행기를 쓸 수 없음 — RAG 내부 실행 비활성·질문 집합 없음·RAG 응답 없음(12.3) |

신규 엔드포인트 추가 시 이 표와 0.7 권한 매트릭스를 함께 갱신한다.

### 0.6 상태값 요약

API 응답에 노출되는 상태값이다. erd.md 8장 코드값과 문자열이 일치한다.

| 도메인(테이블) | 컬럼 | 상태값 | 설명 |
| --- | --- | --- | --- |
| `traces` | `status` | `OK` / `ERROR` | 응답 생성 성공 여부 |
| `evaluations` | `routedReason` | `threshold` / `sample` / `none` | 2단계 전달 사유 |
| `evaluations` | `label` | `SUPPORTED` / `HALLUCINATED` / `UNVERIFIABLE` | 채점 라벨 |
| `incidents` | `status` | `OPEN` / `INVESTIGATING` / `RESOLVED` / `DISMISSED` | 인시던트 진행 상태 |
| `incidents` | `metric` | `quality_score` / `hallucination_rate` / `embedding_distance` | 감지 지표 |
| `quality_windows` | `detectorName` | `fixed_threshold` / `ks_test` / `embedding_distance` | 드리프트 판정기. interfaces.md `DriftDetectorName` Enum 값 |
| `version_changes` | `source` | `deploy` / `injection` / `console` | 변경 출처 |
| `versions` | `kind` | `prompt` / `model` / `retrieval` / `judge_prompt` / `routing` / `pricing` / `notification` | 버전 종류 |
| `injection_runs` | `status` | `RUNNING` / `COMPLETED` / `ABORTED` | 실험 회차 상태 |
| `injection_runs` | `mode` | `experiment` / `demo` | 실험용·시연용 구분 |
| `notifications` | `status` | `PENDING` / `SENT` / `FAILED` | 알림 발송 상태 |

### 0.7 권한 매트릭스

| API 그룹 | `GUEST` | `OPERATOR` | 내부(`COLLECTOR`·`WORKER`) |
| --- | --- | --- | --- |
| 1. 인증 (`/auth/login`) | ✅ | ✅ | — |
| 1. 인증 (`/auth/logout`, `/auth/me`) | ❌ 401 | ✅ | — |
| 2. 품질 지표 | ❌ 401 | ✅ 조회 | — |
| 3. 트레이스 | ❌ 401 | ✅ 조회 | — |
| 4. 버전·비교 | ❌ 401 | ✅ 조회 | — |
| 5. 인시던트 조회 | ❌ 401 | ✅ 조회 | — |
| 5. 인시던트 상태 변경 | ❌ 401 | ✅ **쓰기** | — |
| 6. 라우팅 정책 조회 | ❌ 401 | ✅ 조회 | — |
| 6. 라우팅 정책 변경 | ❌ 401 | ✅ **쓰기** → 변경 이력 기록 | — |
| 7. 알림 설정 | ❌ 401 | ✅ **쓰기** → 변경 이력 기록 | — |
| 8. 실험 지표 | ❌ 401 | ✅ 조회 | — |
| 9. 주입 실험 조회 | ❌ 401 | ✅ 조회 | — |
| 9. 주입 실험 실행 | ❌ 401 | ✅ **쓰기** | — |
| 10. 수집 (Ingest) | 🚫 네트워크 차단 | 🚫 네트워크 차단 | ✅ |
| 11. MCP 도구 | — | — | ✅ **조회 전용**(`AGENT`, DB read-only) |
| `/health` | ✅ | ✅ | ✅ |

- `OPERATOR`의 쓰기 행위는 `version_changes`에 `source='console'`로 기록된다(ADR-005).
- Ingest API는 Docker 내부 네트워크에만 바인드한다. 인증이 아니라 **네트워크 격리**로 보호한다(policies.md 1.5).
- `AGENT`의 조회 전용 제한은 **DB 계정 권한**으로 강제한다(ADR-007).

### 0.8 Rate Limit 정책

| 대상 API | 제한 기준 | 윈도우 | 초과 시 응답 |
| --- | --- | --- | --- |
| `POST /auth/login` | 아이디+IP 조합 **5회 실패** | 10분 | `429 LOGIN_ATTEMPTS_EXCEEDED` + `Retry-After: 600` |
| `POST /injections` | **동시 1건** | — | `409 INJECTION_ALREADY_RUNNING` |
| `POST /notification-settings/preview` | 사용자당 **20회** | 1분 | `429 RATE_LIMITED` + `Retry-After: 60` |
| 조회 API 전체 | 사용자당 **300회** | 1분 | `429 RATE_LIMITED` + `Retry-After: 60` |
| `POST /internal/v1/traces` | 제한 없음 | — | 수집을 막으면 안 된다 |

### 0.9  **API 작성 템플릿 (신규 추가 시 사용)**

> 신규 엔드포인트를 추가할 때 아래 링크의 템플릿을 복사해 사용한다.  
> 추가 후 0.5 에러 코드 표와 0.7 권한 매트릭스도 함께 갱신한다.

**API 작성 템플릿:** [docs\specs\template\api-template.md](docs\specs\template\api-template.md)

- 응답 형식 규약:
    - 성공 응답: `ResponseEntity<ApiResponse<T>>`
        - `success`/`errorCode`/`message`/`data` 4필드 고정
        - 성공 시 `errorCode: null`
    - 목록 응답: `PageResponse`(0.4 페이징 표준 사용)
- 에러 코드 정렬 규약: HTTP 상태코드 오름차순 → 같은 코드 내에서는 흐름 순
- 신규 엔드포인트 추가 시 0.5 에러 코드 표와 0.7 권한 매트릭스도 함께 갱신한다 (누락 방지를 위해 PR 체크리스트에 포함).

---

## 1. 인증

### 1.1 엔드포인트 목록

| Method | URL | 설명 | 인증 |
| --- | --- | --- | --- |
| POST | `/api/v1/auth/login` | 로그인, 세션 쿠키 발급 | 공개 🔓 |
| POST | `/api/v1/auth/logout` | 현재 세션 폐기 | 로그인 필요 |
| GET | `/api/v1/auth/me` | 현재 로그인 사용자 확인 | 로그인 필요 |

### 1.2 로그인

| 항목 | 값 |
| --- | --- |
| **Method / URI** | `POST /api/v1/auth/login` |
| **인증** | 공개 🔓 |
| **Rate Limit** | 아이디+IP 5회 실패 / 10분 (0.8) |
| **대응 테이블** | `users`, `sessions` |
| **담당** | `AI-SVC` |

**요청 바디**

| key | 타입 | 필수 | 설명 |
| --- | --- | --- | --- |
| `username` | string | Y | 로그인 아이디. 3~50자 |
| `password` | string | Y | 비밀번호. 12자 이상 |

**응답 바디**: `{ userId, username, displayName, expiresAt }` + `Set-Cookie: session=<token>; HttpOnly; Secure; SameSite=Lax`

**에러**: `INVALID_REQUEST` 400 / `UNAUTHORIZED` 401 / `LOGIN_ATTEMPTS_EXCEEDED` 429

**비고**

- 비밀번호는 argon2id로 검증한다(policies.md 1.4). 아이디 없음과 비밀번호 불일치를 구분하지 않고 동일한 `UNAUTHORIZED`를 반환한다.
- 쿠키는 브라우저가 자동 처리하므로 프론트에서 저장 로직을 만들지 않는다.

### 1.3 로그아웃

- `POST /api/v1/auth/logout` — 현재 세션의 `revoked_at`을 채우고 쿠키를 만료시킨다. 
- 응답: `200`, `Set-Cookie: session=; Max-Age=0`.

### 1.4 현재 사용자 조회

- `GET /api/v1/auth/me` — 콘솔 진입 시 세션 유효성 확인. 
- 401이면 로그인 화면으로 이동. 
- 에러: `SESSION_EXPIRED` / `SESSION_REVOKED`.

---

## 2. 품질 지표 (대시보드)

### 2.1 엔드포인트 목록

| Method | URL | 설명 |
| --- | --- | --- |
| GET | `/api/v1/metrics/summary` | 요약 카드(평균 품질·환각 비율·비용·지연) |
| GET | `/api/v1/metrics/timeseries` | 품질 시계열 + 버전 변경 주석 |
| GET | `/api/v1/metrics/cost` | 버전별·시간대별 비용 집계 |

### 2.2 요약 지표 조회

| 항목 | 값 |
| --- | --- |
| **Method / URI** | `GET /api/v1/metrics/summary` |
| **인증** | 로그인 필요 |
| **대응 테이블** | `traces`, `evaluations` |
| **담당** | `AI-SVC` |

**요청 파라미터**: `from`, `to`(필수, UTC ISO 8601, 최대 90일), `promptVersionId`(선택)

**응답 바디**

| key | 설명 | 타입 | Nullable |
| --- | --- | --- | --- |
| `traceCount` | 요청 수 | number | N |
| `avgQualityScore` | 평균 품질 점수 | number | Y |
| `hallucinationRate` | 환각 판정 비율 | number | Y |
| `totalCostUsd` | 총비용 | number | N |
| `generationCostUsd` | 생성 비용 | number | N |
| `evaluationCostUsd` | 검사 비용 | number | N |
| `p95LatencyMs` | 응답 지연 p95 | number | N |
| `stage2Ratio` | 2단계 전달 비율 | number | N |

**비고**

- `avgQualityScore`는 stage 2 결과가 있으면 그 값, 없으면 `1 − stage_1_score`로 표시 레이어에서 변환한 값이다(erd.md 1장 점수 방향 원칙). stage 2는 전체의 일부이므로 프론트는 `stage2Ratio`를 함께 표시한다.
- 표본 0건이면 평균·비율은 `null` 반환. `0`으로 채우지 않는다.
- 집계 대상은 `traces.started_at`이 `[from, to)`에 드는 트레이스다. 평가자가 여럿이면 같은 단계에서 가장 최근 행을 쓴다.
- `hallucinationRate` = 1단계 결과가 있는 트레이스 중 최종 라벨이 `HALLUCINATED`인 비율. 최종 라벨은 stage 2 라벨이 있으면 그 값, 없으면 stage 1 라벨이다.
- `stage2Ratio` = 1단계 결과가 있는 트레이스 중 stage 2 결과가 있는 비율. 1단계 결과가 0건이면 `0`.
- `evaluationCostUsd`는 집계 대상 트레이스에 딸린 `evaluations.cost_usd` 합계, `generationCostUsd`는 `traces.cost_usd` 합계다.
- `p95LatencyMs`는 `traces.latency_ms`의 p95다. 트레이스가 0건이면 `0`.

### 2.3 품질 시계열 조회

| 항목 | 값 |
| --- | --- |
| **Method / URI** | `GET /api/v1/metrics/timeseries` |
| **인증** | 로그인 필요 |
| **대응 테이블** | `quality_windows`, `version_changes` |
| **담당** | `AI-SVC` |

**요청 파라미터**: `from`, `to`(필수), `metric`(기본 `quality_score`), `detectorName`, `windowSizeSec`(기본 `300`)

**응답 바디**

| key | 설명 | 타입 | Nullable |
| --- | --- | --- | --- |
| `points[].windowStart` | 창 시작. **`traces.started_at` 기준으로 배분된 창** | string (ISO 8601) | N |
| `points[].sampleCount` | 창 내 표본 수 | number | N |
| `points[].value` | 지표 값. stage 2 있으면 그 값, 없으면 `1 − stage_1_score`(erd.md 1장 점수 방향 원칙) | number | Y |
| `points[].isDrift` | 저하 판정 여부 | boolean | N |
| `points[].deferred` | 표본 부족 판정 보류 | boolean | N |
| `annotations[].changedAt` | 변경 시각 | string | N |
| `annotations[].changeId` | 변경 이력 ID | number | N |
| `annotations[].kind` | 버전 종류 | string | N |
| `annotations[].source` | `deploy`/`injection`/`console` | string | N |
| `annotations[].label` | 표시 문구 | string | N |

**프론트 계약**

- `deferred: true`인 점은 선을 끊지 말고 **회색 점**으로 표시한다. 값이 없는 것과 저하가 아닌 것은 다르다.
- 폴링 주기는 30초 기본. 창 길이가 5분이라 더 자주 호출해도 값이 바뀌지 않는다.

**비고**

- `quality_windows` 사전 집계를 읽는다. 응답 시간 제약(p95 1초) 때문에 `evaluations`를 실시간 집계하지 않는다.
- `detectorName`을 생략하면 `fixed_threshold` 행을 읽는다. 판정기 3종이 같은 창을 각각 기록하므로 한 번에 1종만 돌려준다.
- `points[].value`는 `metric`별로 `quality_score` → `mean_score`, `hallucination_rate` → `hallucination_rate`, `embedding_distance` → `drift_score` 컬럼이다.
- `points[].deferred`는 `drift_score IS NULL`로 판단한다. 표본 30건 미만·baseline 부족 창은 `drift_score`를 비워 두기 때문이다(policies.md 3.4).
- `annotations`는 `version_changes.changed_at`이 `[from, to)`에 드는 변경이다. `label`은 `{kind}: {이전 버전명} → {새 버전명}`이고, 이전 버전이 없으면 `{kind}: {새 버전명}`이다.

### 2.4 비용 집계 조회

- `GET /api/v1/metrics/cost` — `from`, `to`(필수, 최대 90일), `groupBy`(`version`|`hour`, 기본 `version`). 
- 응답: `{ items[], projectedFullJudgeCostUsd, savingRate }`. `projectedFullJudgeCostUsd`는 추정값임을 화면 문구에 드러낸다.

| key | 설명 | 타입 | Nullable |
| --- | --- | --- | --- |
| `items[].key` | 묶음 키. `version`이면 프롬프트 `versionId`(문자열), `hour`이면 시간대 시작 시각(ISO 8601) | string | Y |
| `items[].label` | 표시 문구. `version`이면 프롬프트 버전명, `hour`이면 `key`와 같다 | string | Y |
| `items[].traceCount` | 요청 수 | number | N |
| `items[].generationCostUsd` | 생성 비용 합계 | number | N |
| `items[].evaluationCostUsd` | 검사 비용 합계 | number | N |
| `items[].stage2Count` | 2단계 채점 건수 | number | N |
| `projectedFullJudgeCostUsd` | 1단계 결과가 있는 트레이스 전부를 2단계로 채점했다고 가정한 추정 비용 | number | Y |
| `savingRate` | `1 − 실제 검사 비용 / projectedFullJudgeCostUsd` | number | Y |

- `groupBy=version`은 프롬프트 버전으로 묶는다(대시보드 필터와 같은 축). 버전이 연결되지 않은 트레이스는 `key`·`label`이 `null`인 묶음 하나로 모은다.
- `projectedFullJudgeCostUsd` = 기간 내 2단계 채점 1건 평균 비용 × 1단계 결과가 있는 트레이스 수. 2단계 채점이 0건이면 추정할 수 없으므로 `null`이고, 이때 `savingRate`도 `null`이다.

---

## 3. 트레이스

### 3.1 엔드포인트 목록

| Method | URL | 설명 |
| --- | --- | --- |
| GET | `/api/v1/traces` | 트레이스 목록(필터·페이징) |
| GET | `/api/v1/traces/{traceId}` | 트레이스 상세(문맥·하이라이트·채점) |

### 3.2 트레이스 목록 조회

| 항목 | 값 |
| --- | --- |
| **Method / URI** | `GET /api/v1/traces` |
| **인증** | 로그인 필요 |
| **대응 테이블** | `traces`, `evaluations` |
| **담당** | `AI-SVC` |

**요청 파라미터**: `from`/`to`(필수, 최대 90일), `promptVersionId`, `retrievalVersionId`, `minScore`/`maxScore`(1단계 의심 점수 범위, 0.0~1.0), `routedReason`, `label`, `keyword`(2자 이상), `page`/`size`/`sort`

**응답 바디**: 0.4 페이징 표준. 원소:

| key | 설명 | 타입 | Nullable |
| --- | --- | --- | --- |
| `traceId` | trace id (hex32) | string | N |
| `startedAt` | 요청 시각 | string | N |
| `questionPreview` | 질문 앞 120자 | string | N |
| `answerPreview` | 응답 앞 120자 | string | Y |
| `stage1Score` | 1단계 환각 의심 점수 (높을수록 의심↑) | number | Y |
| `stage2Score` | 2단계 품질 점수 (높을수록 좋음↑) | number | Y |
| `label` | 채점 라벨 | string | Y |
| `routedReason` | 라우팅 사유 | string | N |
| `costUsd` | 요청 비용 | number | N |
| `latencyMs` | 응답 지연 | number | N |
| `versions` | `{prompt, model, retrieval}` 버전명 | object | Y |

**비고**

- 목록에는 본문 전문을 싣지 않는다. 응답 크기 1MB 제한(policies.md 5)을 지키기 위해 미리보기만 반환하고 전문은 상세에서 준다.
- 점수·라벨·라우팅 사유는 단계별 최신 평가 1건 기준이다(2.2 비고와 같다). `label`은 stage 2 라벨이 있으면 그 값, 없으면 stage 1 라벨이다. 1단계 검사 전이면 `routedReason`은 `none`이다.
- `minScore`·`maxScore`는 1단계 점수에 적용하며 1단계 결과가 없는 트레이스는 제외된다. `routedReason`·`label` 필터도 위 기준 값에 적용한다.
- `keyword`는 질문·응답 본문에 대한 대소문자 무시 부분 일치(`ILIKE`)다. `%`·`_`는 문자 그대로 찾는다.
- `sort`는 `startedAt`(기본, `desc`)·`costUsd`·`latencyMs` 중 하나와 `asc`/`desc`다. 같은 값이면 `startedAt desc`로 정렬한다.

### 3.3 트레이스 상세 조회

| 항목 | 값 |
| --- | --- |
| **Method / URI** | `GET /api/v1/traces/{traceId}` |
| **인증** | 로그인 필요 |
| **대응 테이블** | `traces`, `spans`, `evaluations`, `versions` |
| **담당** | `AI-SVC` |

**응답 바디**

| key | 설명 | 타입 | Nullable |
| --- | --- | --- | --- |
| `traceId` | 식별자 | string | N |
| `question` | 질문 전문 | string | N |
| `answer` | 응답 전문 | string | Y |
| `contexts[]` | 검색 문맥 `{docId, score, text}`. 수집 데이터에 점수가 없으면 `score`는 `null` | array | Y |
| `status` | `OK` / `ERROR` | string | N |
| `evaluations[].stage` | 1 또는 2 | number | N |
| `evaluations[].evaluatorKey` | 평가자 식별자. 형식: `{모델명}-{서빙형식}`(interfaces.md `Detector.name` 참조) | string | N |
| `evaluations[].score` | 1단계: 환각 의심 점수(높을수록 의심↑) / 2단계: 품질 점수(높을수록 좋음↑) | number | N |
| `evaluations[].label` | 라벨 | string | Y |
| `evaluations[].routedReason` | 라우팅 사유 | string | N |
| `evaluations[].reason` | 채점 이유(2단계) | string | Y |
| `evaluations[].spans[]` | 하이라이트 구간 `{start, end, text}`. `confidence`는 interfaces.md 결정(B)에 따라 제외 | array | Y |
| `evaluations[].costUsd` | 검사 비용 | number | N |
| `spans[]` | 단계별 스팬 `{name, kind, startedAt, endedAt, durationMs}` | array | Y |
| `versions` | `{prompt, model, retrieval}` — 각 `{id, name}` | object | Y |
| `usage` | `{inputTokens, outputTokens}` | object | N |
| `costUsd` / `latencyMs` | 요청 비용·지연 | number | N |
| `injectionRunId` | 주입 실험 회차 UUID | string | Y |
| `truncated` | `{question, answer, contexts}` — 수집 단계에서 잘린 본문이 있는지 | object | N |

**에러**: `INVALID_REQUEST` 400 / `UNAUTHORIZED` 401 / `TRACE_NOT_FOUND` 404

**프론트 계약**

- `evaluations[].spans[].start`/`end`는 **`answer` 문자열 기준 오프셋**이다. 원문을 가공(trim·치환)한 뒤 하이라이트를 적용하면 위치가 어긋난다.
- `evaluations`는 평가자가 여럿일 수 있다(공개 모델 ↔ 자체 모델 비교, 교차 채점). 같은 `stage`에 행이 여러 개여도 화면이 깨지지 않아야 한다.
- 2단계 결과가 없는 트레이스(`routedReason: "none"`)가 정상 다수다.
- `truncated`의 값이 `true`이면 본문 끝에 "잘림" 표시를 붙인다. 원문을 다시 요청하는 경로는 없다.

**본문 잘림과 1MB 제한**

- 본문은 수집 단계(SDK)에서 telemetry.md 4.3 상한(질문 8KB·응답 32KB·문맥 128KB)으로 잘린 채 저장된다. 상세 응답은 이 저장값을 그대로 주므로 1MB를 넘지 않고, API에서 다시 자르지 않는다.
- 잘림 여부는 `rag.request`·`rag.retrieve` 스팬의 `app.content.*_truncated` 속성에서 읽는다.
- 1단계 탐지도 같은 잘린 `answer`를 입력으로 받으므로, 하이라이트 오프셋은 응답의 `answer`와 항상 맞는다.

---

## 4. 버전 및 비교

### 4.1 엔드포인트 목록

| Method | URL | 설명 |
| --- | --- | --- |
| GET | `/api/v1/versions` | 버전 목록(종류별) |
| GET | `/api/v1/version-changes` | 변경 이력(기간) |
| GET | `/api/v1/versions/compare` | 두 버전 품질 비교 |

### 4.2 버전 목록 조회

- `GET /api/v1/versions` — `kind`(필수), `page`/`size`. 최신 생성순(`createdAt desc`).
- 응답: 페이징, 원소 `{ versionId, kind, name, contentHash, gitCommit, createdAt, config, configTruncated }`. 
- `config`는 2KB로 잘라 반환하고 `configTruncated`를 함께 준다. JSON 직렬화 결과가 2,048바이트 이하면 `config`는 객체 그대로이고 `configTruncated: false`다. 넘으면 직렬화 문자열의 앞 2,048바이트를 문자열로 주고 `configTruncated: true`다.

### 4.3 변경 이력 조회

- `GET /api/v1/version-changes` — `from`, `to`(필수), `kind`, `source`(선택). 
- 에이전트의 `list_version_changes` 도구와 **같은 데이터**를 노출한다.
- 응답 원소: `{ changeId, kind, source, fromVersion: {id, name}, toVersion: {id, name}, gitCommit, actor, changedAt }`
- 응답은 페이징 없는 배열이고 최신순(`changedAt desc`)이다. MCP 도구와 같은 순서다. 기간은 최대 90일이다.
- `fromVersion`은 첫 등록이면 `null`이다.

### 4.4 버전 비교

| 항목 | 값 |
| --- | --- |
| **Method / URI** | `GET /api/v1/versions/compare` |
| **인증** | 로그인 필요 |
| **대응 테이블** | `traces`, `evaluations` |
| **담당** | `AI-MDL` (화면) / `AI-SVC` (API) |

**요청 파라미터**: `kind`(필수), `versionIdA`/`versionIdB`(필수), `from`/`to`(선택)

**응답 바디**: `{ a, b }` 각각 `{ versionName, sampleCount, meanScore, stdScore, scoreHistogram[], hallucinationRate, avgCostUsd, p95LatencyMs }`, `significance: { testName, pValue, isSignificant, note }`

**프론트 계약**: 표본 수를 숫자로 반드시 표시한다. `isSignificant: false`일 때 차이를 강조색으로 칠하지 않는다.

**에러**: `INVALID_REQUEST` 400 (`kind`가 `prompt`·`model`·`retrieval`이 아님) / `INVALID_TIME_RANGE` 400 / `VERSION_NOT_FOUND` 404 (버전이 없거나 `kind`가 다름)

**비고**

- 트레이스에 연결되는 버전은 `prompt`·`model`·`retrieval` 3종뿐이므로 `kind`는 이 셋만 받는다.
- 모집단은 해당 버전이 연결되고 **버전 3종이 모두 연결된** 트레이스 중 1단계 결과가 있는 것이다(policies.md 3.1). `from`·`to`를 주면 `traces.started_at`의 `[from, to)`로 좁힌다(최대 90일).
- 점수는 2.2와 같은 품질 점수(단계별 최신 평가, stage 2 우선)다. `stdScore`는 표본 표준편차이고 표본이 2건 미만이면 `null`이다.
- `scoreHistogram[]`은 0.1 간격 10칸의 건수다. 마지막 칸은 1.0을 포함한다.
- `hallucinationRate`는 2.2와 같은 정의다. 1단계 결과가 있는 트레이스 중 최종 라벨이 `HALLUCINATED`인 비율이며 `UNVERIFIABLE`도 분모에 들어간다. 6.2의 `UNVERIFIABLE` 제외는 누락률 추정 비율(`p̂_low`·`p̂_high`)에만 해당한다.
- `avgCostUsd`는 요청 1건당 생성 비용 + 검사 비용의 평균이다.
- `significance`는 운영 트래픽처럼 질문이 겹치지 않는 독립 표본을 전제로 품질 점수에 Mann–Whitney U 양측 검정(α=0.05)을 쓴다(experiments/protocol.md 참고절). `testName`은 `mann_whitney_u`다.
- 두 버전 중 하나라도 표본이 **30건 미만**이면 `pValue: null`, `isSignificant: false`, `note`에 "표본 부족으로 유의성 판단 불가"를 준다. 30건은 드리프트 판정의 최소 표본(policies.md 3.4)과 같은 값이다.

---

## 5. 인시던트

### 5.1 엔드포인트 목록

| Method | URL | 설명 |
| --- | --- | --- |
| GET | `/api/v1/incidents` | 인시던트 목록 |
| GET | `/api/v1/incidents/{incidentId}` | 인시던트 상세 |
| PATCH | `/api/v1/incidents/{incidentId}` | 상태 변경(오탐 처리) |

### 5.2 인시던트 목록 조회

- `GET /api/v1/incidents` — `from`, `to`(필수, `detected_at` 기준 `[from, to)`), `status`(다중 가능 — `status=OPEN&status=INVESTIGATING`), `metric`, `page`·`size`. 정렬은 `detectedAt` 최신순 고정.
- 응답: 0.1 페이지 형식. 원소 `{ incidentId, metric, detectorName, status, detectedAt, estimatedStartAt, resolvedAt, top1Summary, agentFallback }`.
- `top1Summary`는 `agent_result.candidates[0].label`, 조사 전이거나 후보가 없으면 `null`.
- **오탐 횟수**(정책 4)는 `status=DISMISSED`로 거른 `totalElements`다.

### 5.3 인시던트 상세 조회

| 항목 | 값 |
| --- | --- |
| **Method / URI** | `GET /api/v1/incidents/{incidentId}` |
| **인증** | 로그인 필요 |
| **대응 테이블** | `incidents`, `quality_windows`, `version_changes`, `agent_steps`, `notifications` |
| **담당** | `AI-SVC` |

**응답 바디**

| key | 설명 | 타입 | Nullable |
| --- | --- | --- | --- |
| `incidentId` / `metric` / `detectorName` / `status` | 기본 정보 | string | N |
| `detectedAt` / `estimatedStartAt` / `resolvedAt` | 시각 | string | Y |
| `agentFallback` | 규칙 기반 대체 여부 | boolean | N |
| `timeline[]` | 품질 창 `{windowStart, value, sampleCount, isDrift}` | array | N |
| `changes[]` | 같은 구간의 변경 이력(4.3과 동일 구조) | array | N |
| `causeCandidates[].rank` / `.changeId` / `.label` / `.confidence` / `.evidence` / `.evidenceTraceIds[]` | 원인 후보 | — | — |
| `investigation[].stepNo` / `.toolName` / `.toolArgs` / `.resultSummary` / `.usage` | 조사 과정 | — | — |
| `notifications[]` | 알림 이력 `{channel, status, sentAt}` | array | Y |
| `agentSummary` / `fallbackReason` | `agent_result.summary`·`.fallback_reason`. 조사 전이면 `null` | string | Y |

**에러**: `UNAUTHORIZED` 401 / `INCIDENT_NOT_FOUND` 404

- `timeline[]`·`changes[]` 구간은 `[estimated_start_at − 2시간, (resolved_at 또는 현재) + 30분)`이다. `timeline[]`은 인시던트의 지표·판정기 창(창 길이 `DRIFT_WINDOW_MINUTES`), `value`는 2.3 `points[].value`와 같다.
- `causeCandidates[]`는 `rank` 순, `confidence`는 규칙 기반 결과면 `null`이다.
- `investigation[]`은 `agent_steps`의 `step_no` 순이다. `resultSummary`는 도구 결과 객체(실패 시 `null`), `errorMessage`는 실패 사유, `usage`는 `{inputTokens, outputTokens}`다.

**비고**: 조사 과정을 그대로 노출하는 것이 이 화면의 목적이다. 에이전트 결론을 사람이 검증하는 설계의 핵심이다(ADR-007). `causeCandidates`는 `incidents.agent_result.candidates`(erd.md `incidents` 비고)를 그대로 옮긴다.

### 5.4 인시던트 상태 변경

- `PATCH /api/v1/incidents/{incidentId}`
- 요청: `{ status: "DISMISSED", note: string? }`. `status`는 `DISMISSED`만 받는다(그 외 400). `note`(최대 500자)는 저장 컬럼이 없어 서버 로그에만 남긴다.
- 응답: `{ incidentId, status, resolvedAt }` (`resolvedAt` = 처리 시각).
- 에러: `INCIDENT_NOT_FOUND` 404 / `INCIDENT_ALREADY_CLOSED` 409.
- `UPDATE … WHERE status IN ('OPEN','INVESTIGATING')` 조건부 갱신으로 처리한다. 조사 중에 오탐 처리되면 조사 결과는 저장하지 않고 알림도 보내지 않는다(정책 3.5·3.6). 
- `RESOLVED`로의 수동 전이는 제공하지 않는다.

---

## 6. 라우팅 정책

### 6.1 엔드포인트 목록

| Method | URL | 설명 |
| --- | --- | --- |
| GET | `/api/v1/routing-policy` | 현재 정책 조회 |
| GET | `/api/v1/routing-policy/simulation` | τ·r 격자의 정확도–비용 곡선 |
| PUT | `/api/v1/routing-policy` | 정책 적용(쓰기) |

### 6.1.1 현재 정책 조회

- `GET /api/v1/routing-policy`
- 응답: `{ threshold, sampleRate, versionId, source, changedAt, changedBy }`
  - 워커와 같은 규칙으로 현재 정책을 고른다(policies.md 3.2). `version_changes`(kind=`routing`)의 가장 최근 변경이 가리키는 버전의 `config`(`{"threshold", "sample_rate"}`)다.
  - 변경 이력이 없으면 기동 시 초기값(`WORKER_ONNX_THRESHOLD`·`WORKER_SAMPLE_RATE`)을 돌려주고 `versionId`·`changedAt`·`changedBy`는 `null`, `source`는 `"default"`다.
  - 이력이 있으면 `source`는 그 변경의 출처(`console`·`deploy`·`injection`), `changedBy`는 `actor`(콘솔 적용은 로그인 아이디)다.

### 6.2 정책 시뮬레이션 조회

- `GET /api/v1/routing-policy/simulation` — `from`, `to`(필수), `thresholds`(기본 `0.3,0.5,0.7`), `sampleRates`(기본 `0,0.05,0.1`). 
- 과거 1·2단계 결과를 재사용해 재계산. 실제 LLM을 다시 호출하지 않는다.
- 응답: `grid[]` 원소 `{ threshold, sampleRate, stage2Count, estimatedCostUsd, missRate, savingRate }`, `traceCount`, `baseline: { fullJudgeCostUsd }`, `note`.
- `traceCount`는 아래 계산식의 `N`(기간 `[from, to)`에서 1단계 결과가 있는 트레이스 수)이다. 화면이 시뮬레이션의 기준 표본 수를 표시하는 데 쓴다.
- 누락률은 `routedReason='sample'` 표본 기반 추정이다. 표본 비율이 0인 구간의 데이터로는 계산할 수 없어 `missRate`가 `null`일 수 있다(policies.md 3.2).
- `thresholds`·`sampleRates`는 쉼표 구분 0.0~1.0 값 최대 10개씩이다. 범위를 벗어나면 `INVALID_ROUTING_POLICY` 422.

**계산식** (기간 `[from, to)`의 1단계 결과가 있는 트레이스 N건, 트레이스별 최신 1·2단계 결과 1건씩)

| 필드 | 계산 |
| --- | --- |
| `stage2Count` | `T + r × (N − T)` — `T`는 1단계 점수 `≥ τ`인 건수. 표본 추첨은 기댓값이다(소수 첫째 자리) |
| `savingRate` | `1 − stage2Count / N` (2단계 호출 수 기준, 1단계 서버 비용 제외) |
| `estimatedCostUsd` | `stage2Count × c̄` — `c̄`는 기간 안 2단계 결과의 평균 `cost_usd`. 2단계 결과가 없으면 `null` |
| `baseline.fullJudgeCostUsd` | `N × c̄` (전수 채점 가정) |
| `missRate` | `(1 − r) × Ĥ_low / (Ĥ_high + Ĥ_low)` |

- `Ĥ_low`(점수 `< τ` 구간의 환각 추정 수) = `p̂_low × (N − T)`. `p̂_low`는 점수 `< τ`인 트레이스 중 `routedReason='sample'`로 2단계를 받은 결과의 `HALLUCINATED` 비율이다. 이런 결과가 없으면 `missRate`는 `null`이다.
- `Ĥ_high`(점수 `≥ τ` 구간의 환각 추정 수) = `p̂_high × T`. `p̂_high`는 점수 `≥ τ`이면서 2단계를 받은 결과(사유 무관)의 `HALLUCINATED` 비율이다. 이런 결과가 없으면 0으로 둔다.
- `UNVERIFIABLE`은 비율 계산에서 뺀다. 각 점수 구간 안에서는 2단계를 받은 결과가 그 구간을 대표한다고 가정한다 — 이 가정을 `note`에 싣는다.
- `N = 0`이면 `traceCount`는 0, `grid`는 빈 배열이다.

### 6.3 정책 적용

| 항목 | 값 |
| --- | --- |
| **Method / URI** | `PUT /api/v1/routing-policy` |
| **인증** | 로그인 필요 |
| **Idempotency** | 불필요 (전체 교체, 멱등) |
| **대응 테이블** | `versions`(kind=`routing`), `version_changes` |
| **담당** | `AI-SVC` |

**요청 바디**: `{ threshold: 0.55, sampleRate: 0.05, note?: string }` — 이 적용 자체가 변경이므로 `source='console'`로 이력에 기록된다.

- **이력 기록 시점은 저장(이 요청) 시점이다.** 워커는 배치마다 현재 정책을 다시 읽으므로 별도 배포 단계 없이 다음 배치부터 적용된다(policies.md 3.2, SDD 미결정 S-2 결정).
- 버전은 `versions`(kind=`routing`, `source_path='console:routing-policy'`, `config={"threshold","sample_rate"}`)로 등록하고 `version_changes.actor`에 로그인 아이디를 남긴다.
- `note`는 저장할 컬럼이 없어 서버 로그에만 남긴다(500자 이하).
- 응답: `6.1.1`과 같은 형식(적용 후 현재 정책). 이력이 생겼는지는 `changedAt`으로 구분한다.

**에러**: `INVALID_ROUTING_POLICY` 422

**동시성 보장**: 내용 해시가 같으면 새 버전·이력을 만들지 않는다. 버전 등록과 이력 기록은 한 트랜잭션으로 처리한다.

**프론트 계약**: `sampleRate: 0` 적용 시 "누락률을 측정할 수 없게 된다"는 경고를 띄우고 한 번 더 확인받는다.

---

## 7. 알림 설정

### 7.1 엔드포인트 목록

| Method | URL | 설명 |
| --- | --- | --- |
| GET | `/api/v1/notification-settings` | 현재 설정 조회 |
| PUT | `/api/v1/notification-settings` | 설정 저장(쓰기) |
| POST | `/api/v1/notification-settings/preview` | Slack 메시지 미리보기 |

### 7.2 설정 저장

- `PUT /api/v1/notification-settings` — `{ channel, enabled, scoreThreshold?, costThresholdUsd?, cooldownMinutes?(5~1440, 기본 30) }`. 
- 내용 해시가 같으면 이력을 만들지 않는다.
- 쿨다운 최소 5분: 불변식 "쿨다운 ≥ 드리프트 판정 창" 때문이다(policies.md 2.2). 5분 미만은 422로 거부한다.
- `channel`은 `slack`만 받는다. `scoreThreshold`는 0.0~1.0, `costThresholdUsd`는 0 이상이다. 범위를 벗어나면 `INVALID_NOTIFICATION_SETTINGS` 422.
- 저장은 `versions`(kind=`notification`, `source_path='console:notification-settings'`, `config={channel, enabled, scoreThreshold, costThresholdUsd, cooldownMinutes}`)와 `version_changes`(source=`console`, `actor`=로그인 아이디)를 한 트랜잭션으로 남긴다. 생략한 선택 필드는 `null`(쿨다운은 30)로 저장한다.
- Drift Monitor가 `enabled`·`cooldownMinutes`를 알림 발송에 쓴다(policies.md 3.6). `scoreThreshold`·`costThresholdUsd`는 저장만 한다.
- 응답과 `GET /api/v1/notification-settings` 응답: `{ channel, enabled, scoreThreshold, costThresholdUsd, cooldownMinutes, webhookConfigured, versionId, changedAt, changedBy }`
  - 저장 이력이 없으면 `enabled: true`, 쿨다운은 `DRIFT_NOTIFY_COOLDOWN_MINUTES`, `versionId`·`changedAt`·`changedBy`는 `null`이다.
  - `webhookConfigured`는 품질 알림 Webhook이 설정됐는지만 알린다. URL은 응답에 싣지 않는다(ADR-021).

### 7.3 Slack 메시지 미리보기

- `POST /api/v1/notification-settings/preview` — Rate Limit 20회/분. 
- **외부 호출 없이** 서버 내부 렌더링만 수행한다. 미리보기와 실제 발송이 같은 렌더링 코드를 쓴다(policies.md 3.6).
- 요청 바디는 없다. 가장 최근 인시던트로 본문을 만들고, 인시던트가 없으면 예시 값으로 만든다. 원인 후보는 그 인시던트의 조사 결과 1순위다.
- 응답: `{ title, summary, causeCandidate, evidence, consoleUrl, rendered, sample }` — `rendered`는 Slack에 보낼 `text` 원문, `sample`은 예시 값으로 만들었는지 여부다.

---

## 8. 실험 지표

### 8.1 엔드포인트 목록

| Method | URL | 설명 |
| --- | --- | --- |
| GET | `/api/v1/experiments/judge-reliability` | 채점자–사람 일치도 |
| GET | `/api/v1/experiments/detector-benchmark` | 탐지 모델 정확도–효율 곡선 (SP3) |

### 8.2 채점자 신뢰도 조회

- `GET /api/v1/experiments/judge-reliability` — `judgeKey`(선택), `runId`(선택).
- 응답: `{ runId, judgeKey, sampleCount, agreementRate, agreementRateWithTies, cohensKappa, humanAgreementRate, positionBias: {swapConsistency}, lengthBias: {longerWinRate}, confusionMatrix, disagreements[] }`
  - `confusionMatrix`: `{ labels: ["A","B","tie"], rows: "human", cols: "judge", matrix: number[][] }` — `matrix[사람 판정][채점자 판정]` 건수.
  - `disagreements[]` 원소: `{ questionId, modelA, modelB, turn, human, judge, judgeSwapped, reason }` — `judgeSwapped`는 두 답변 순서를 바꿔 다시 채점한 판정.
  - 비율 필드는 계산할 수 없으면 `null`이다.
- **프론트 계약**: `agreementRate`를 단독으로 크게 띄우지 않는다. `humanAgreementRate`와 나란히 표시해야 수치의 의미가 산다.
- 데이터가 없으면 404가 아니라 `sampleCount: 0`으로 반환하고 화면은 "실험 전" 상태를 표시한다. 이때 `runId`와 지표는 `null`, `disagreements`는 `[]`다.

**저장 위치 (결과 JSON 파일)**

- 실험 지표는 DB 테이블이 아니라 실험 결과 파일(`metrics.json`)에 있고, API가 파일을 읽는다. 실험 스크립트 출력이 이미 이 응답 형식이라 변환 단계를 두지 않는다.
- 결과 디렉터리는 `docs/experiments/results/`(콘솔 설정 `EXPERIMENT_RESULTS_DIR`)이고, 구조는 `protocol.md` > 0.3 저장 경로를 따른다.
- 채점자 신뢰도 회차는 `B/{YYYYMMDD}-judge-reliability-{실험명}-s{seed}/metrics.json`이다. 디렉터리 이름이 `runId`다.
- `runId`가 없으면 `runId` 내림차순(날짜 최신)으로 첫 회차를 고르고, `judgeKey`가 있으면 그 키의 회차 중에서 고른다.
- `runId`는 위 이름 형식만 받는다. 형식이 다르거나 없는 회차는 결과 없음(`sampleCount: 0`)과 같다.
- 응답에 필요한 필드가 없는 파일은 건너뛰고 서버 로그에 남긴다. 파일의 그 밖의 필드(`details` 등)는 응답에 싣지 않는다.

---

## 9. 주입 실험

### 9.1 엔드포인트 목록

| Method | URL | 설명 |
| --- | --- | --- |
| GET | `/api/v1/injections/scenarios` | 사용 가능한 시나리오 목록 |
| POST | `/api/v1/injections` | 시나리오 실행 |
| GET | `/api/v1/injections` | 실험 회차 목록 |
| GET | `/api/v1/injections/{runId}` | 회차 상세 |

### 9.2 시나리오 실행

| 항목 | 값 |
| --- | --- |
| **Method / URI** | `POST /api/v1/injections` |
| **인증** | 로그인 필요 |
| **Idempotency** | 필요 (`Idempotency-Key` 헤더 필수, 60초) |
| **Rate Limit** | 동시 1건 (0.8) |
| **대응 테이블** | `injection_runs`, `injection_events`, `version_changes` |
| **담당** | `AI-SVC` |

**요청 바디**

| key | 설명 | 타입 | 필수 | 제약 |
| --- | --- | --- | --- | --- |
| `scenarioId` | 시나리오 식별자 | string | Y | `SCN-{3자리}` 형식. `configs/scenarios/` 내 파일과 일치 |
| `mode` | 실행 모드 | string | Y | `experiment` / `demo` |
| `seed` | 랜덤 시드 | number | N | 미지정 시 시나리오 기본값 |
| `immediate` | 즉시 주입 여부 | boolean | N | 기본 `false`. `true`면 `at_minute` 무시하고 모든 이벤트를 회차 시작 시각에 예정. `mode='experiment'`와 함께 오면 `400 INVALID_REQUEST`(`field: immediate`) |

```json
// 요청 예시
{ "scenarioId": "SCN-001", "mode": "demo", "seed": 42, "immediate": true }
```

**응답 바디**: `{ runId, scenarioId, mode, status: "RUNNING", startedAt, plannedEvents[] }` — `plannedEvents[]` 원소는 `{ plannedAt, change, isDecoy }`

**상태 코드**: `202` (완료까지 수십 분 걸리므로 즉시 반환)

**에러**: `INVALID_REQUEST` 400 / `SCENARIO_NOT_FOUND` 422 / `INJECTION_ALREADY_RUNNING` 409 / `INJECTION_UNAVAILABLE` 503

- `Idempotency-Key` 누락·UUID 형식 아님 → 400 (`field: Idempotency-Key`).
- 시나리오 파일이 검증 규칙(injection-scenarios.md 4.2)을 어기면 400. `details[]`는 `{ field: "scenario", reason }`로 위반 사유를 모두 담는다.
- 회차 행을 기록한 뒤 RAG 내부 실행(12.3)이 실패하면 회차를 `ABORTED`로 닫고 503 `INJECTION_UNAVAILABLE`(RAG가 409를 돌려주면 409 `INJECTION_ALREADY_RUNNING`).

**동시성 보장**: `injection_runs`에 `status='RUNNING'`인 행이 있으면 409. 검사와 INSERT는 트랜잭션 advisory lock 안에서 해 동시에 두 요청이 와도 한 건만 만든다(test-plan 8.2-9). 같은 사용자가 같은 `Idempotency-Key`로 60초 내 재요청하면 처음 응답(같은 `runId`)을 다시 돌려준다 — 키는 콘솔 프로세스 메모리에 둔다(서버 1대, policies.md 1.1과 같은 이유).

**처리 흐름**: 시나리오 검증 → 회차(`RUNNING`)·예정 이벤트(`planned_at = startedAt + at_minute`, `applied_at` NULL) 커밋 → RAG `POST /internal/v1/injections/{runId}`(12.3) → `202`.

**프론트 계약**

- `202` 수신 후 `GET /api/v1/injections/{runId}`를 10초 간격 폴링.
- 시연에서는 `immediate: true`로 호출. 실험(`experiment`)에서는 쓰지 않는다 — 탐지 지연 측정이 왜곡된다.
- `mode='demo'` 회차는 실험 지표 집계에서 제외된다(policies.md 9.2).

### 9.1-1 시나리오 목록 조회

- `GET /api/v1/injections/scenarios` — `configs/scenarios/`의 시나리오 파일 전체(시나리오 id 순).
- 응답 `data[]` 원소: `{ scenarioId, title, label, seed, traffic: { questionSet, rps, durationMin }, eventCount, valid, errors[], warnings[] }`.
  - 검증 규칙(injection-scenarios.md 4.2) 위반 파일도 `valid: false`와 `errors[]`로 보여준다. 실행 버튼은 `valid: true`일 때만 연다.
  - 디코이 여부·변경 내용은 목록에 싣지 않는다 — 시연 화면에서 정답이 먼저 보이지 않게 한다.

### 9.1-2 회차 목록 조회

- `GET /api/v1/injections?scenarioId=&mode=&status=&page=&size=` — 페이징 응답, `startedAt` 최신순.
- `content[]` 원소: `{ runId, scenarioId, mode, status, seed, startedAt, endedAt }`.

### 9.3 회차 상세 조회

- `GET /api/v1/injections/{runId}` — 없으면 404 `INJECTION_RUN_NOT_FOUND`.
- 응답: `{ runId, scenarioId, scenarioHash, seed, mode, status, baseline, traffic, startedAt, endedAt, events[] }`.
  - `baseline`은 `{ prompt, model, topK, chunkSize }`, `traffic`은 `{ questionSet, rps, durationMin }`(저장은 YAML 키 그대로, 응답만 camelCase).
- `events[]` 원소: `{ plannedAt, appliedAt, change, isDecoy, changeId }`. 
  - `isDecoy: true` 이벤트는 시연 중 화면에서 숨긴다.

---

## 10. 수집 (Ingest API, 내부 전용)

### 10.1 엔드포인트 목록

| Method | URL | 설명 |
| --- | --- | --- |
| POST | `/internal/v1/traces` | 트레이스 배치 수집 |
| GET | `/health` | 헬스체크 |

### 10.2 트레이스 수집

| 항목 | 값 |
| --- | --- |
| **Method / URI** | `POST /internal/v1/traces` |
| **인증** | **내부 전용** — Docker 내부 네트워크에만 바인드 |
| **Rate Limit** | 없음 |
| **대응 테이블** | `traces`, `spans`, `eval_jobs` |
| **담당** | `AI-SVC` |

**요청**: 
- `X-Ingest-Source: collector` 헤더 필수. 없으면 `403 FORBIDDEN`.
- 본문은 OTel Collector `otlphttp` exporter가 보내는 **OTLP/HTTP JSON**(`ExportTraceServiceRequest`, `Content-Type: application/json`)이다. Collector는 표준 OTLP만 보낼 수 있으므로 별도 형식으로 변환하지 않는다(ADR-013).
  - `resourceSpans[].resource.attributes`의 `service.name`, `resourceSpans[].scopeSpans[].spans[]`
  - 스팬: `traceId`(hex 32) · `spanId`(hex 16) · `parentSpanId` · `name` · `startTimeUnixNano`/`endTimeUnixNano`(문자열) · `attributes[]`(`gen_ai.*`·`app.*`, `intValue`는 문자열) · `status.code`
- Ingest가 `traceId`별로 스팬을 묶어 아래 트레이스 모델로 조립한다. 한 요청의 트레이스 수는 1~500건(Collector `send_batch_max_size`)이고 넘으면 `400 INVALID_REQUEST`.

**트레이스 조립 규칙**

| `traces` 컬럼 | 출처 |
| --- | --- |
| `trace_id` · `started_at` · `ended_at` · `latency_ms` | `rag.request` 스팬 (FastAPI·LLM SDK 자동 계측 스팬이 그 위에 루트로 붙을 수 있으며, 그 스팬들은 `spans`에 `OTHER`로 함께 저장한다) |
| `service_name` | 리소스 `service.name` |
| `question` · `answer` · `cost_usd` · 버전 id 3종 · `injection_run_id` | `rag.request` 스팬 `app.content.*` · `app.cost.usd` · `app.version.*_id` · `app.injection.run_id` |
| `contexts` | `rag.retrieve` 스팬 `app.content.contexts`(JSON) |
| `provider` · `model_name` · 토큰 | `gen_ai.*` 스팬 (`gen_ai.response.model` 우선) |
| `status` · `error_message` | `rag.request` 상태 ERROR·`http.response.status_code >= 400`·응답 없음 → `ERROR`, `exception.type` |

- 존재하지 않는 버전 id는 NULL로 저장한다(원인 분석 모집단에서만 빠진다, policies.md 3.1).
- `rag.request` 스팬 없이 도착한 스팬은 같은 `traceId`의 트레이스가 이미 저장돼 있으면 그 트레이스에 붙이고(응답에서는 `accepted`로 센다), 없으면 `ROOT_SPAN_MISSING`으로 거부한다. 이미 있는 트레이스를 다시 받으면 `duplicated`로 세고, 빠져 있던 스팬만 붙인다. Collector는 `groupbytrace` 프로세서로 트레이스 단위로 모아 보내므로 정상 경로에서는 루트와 자식이 함께 도착한다.

**응답**: `{ accepted: number, duplicated: number, rejected: [{traceId, reason}] }` `200`

- 거부 사유: `INVALID_TRACE_ID` · `INVALID_SPAN_ID` · `INVALID_TIMESTAMP` · `ROOT_SPAN_MISSING` · `MISSING_QUESTION` · `CONSTRAINT_VIOLATION`
- Collector는 2xx 응답을 성공으로 처리한다. 본문은 OTLP 응답 형식이 아니어도 된다.

**동시성 보장**

- `traceId` UNIQUE 제약으로 중복 흡수. 이미 있는 trace id는 `duplicated` 카운트.
- `traces` INSERT와 `eval_jobs` INSERT는 **같은 트랜잭션**이다(ADR-004, policies.md 3.1).
- 배치 중 일부 형식 위반은 그 건만 `rejected`에 담고 나머지는 저장한다.
- `status='ERROR'` 트레이스는 저장하되 검사 작업을 등록하지 않는다.

### 10.3 헬스체크

- `GET /health` — 공개 🔓. 
- 응답: `{ status: "UP"|"DEGRADED", db: "UP"|"DOWN", evalQueueDepth: number, budgetExceeded: boolean }`. 
- 버전·내부 경로·에러 상세를 노출하지 않는다.

---

## 11. MCP 도구 (에이전트 조회 전용)

모든 도구는 **DB read-only 계정**으로만 동작하며 쓰기 도구는 존재하지 않는다(ADR-007).

### 11.1 도구 목록

| 도구명 | 설명 | 대응 테이블 | 대응 Console API |
| --- | --- | --- | --- |
| `list_version_changes` | 기간 내 변경 이력 조회 | `version_changes`, `versions` | 4.3 |
| `get_quality_timeseries` | 지표·기간·버전별 품질 시계열 | `quality_windows` | 2.3 |
| `compare_versions` | 두 버전의 지표 차이와 표본 수 | `traces`, `evaluations` | 4.4 |
| `search_traces` | 조건에 맞는 트레이스 요약 | `traces`, `evaluations` | 3.2 |
| `get_judge_feedback` | 특정 트레이스의 채점 근거 | `evaluations` | 3.3 |

다섯 도구는 Console API와 **같은 데이터를 본다.** 에이전트가 사람이 볼 수 없는 정보로 결론을 내지 않게 하기 위한 설계다.

### 11.2 도구 스키마

```json
{
  "name": "list_version_changes",
  "description": "지정 기간에 발생한 버전 변경 이력을 최신순으로 반환한다.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "from": { "type": "string", "description": "시작 시각 (ISO 8601 UTC)" },
      "to":   { "type": "string", "description": "종료 시각 (ISO 8601 UTC)" },
      "kind": { "type": "string", "enum": ["prompt","model","retrieval","judge_prompt","routing","pricing","notification"] }
    },
    "required": ["from", "to"]
  }
}
```

```json
{
  "name": "compare_versions",
  "description": "두 버전의 평균 품질·환각 비율·비용·지연을 표본 수와 함께 비교한다.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "kind": { "type": "string" },
      "versionIdA": { "type": "integer" },
      "versionIdB": { "type": "integer" },
      "from": { "type": "string" },
      "to":   { "type": "string" }
    },
    "required": ["kind", "versionIdA", "versionIdB"]
  }
}
```

```json
{
  "name": "search_traces",
  "description": "버전·점수 범위·라벨 조건으로 트레이스를 찾아 요약을 반환한다. 본문은 300자로 잘린다.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "from":      { "type": "string" },
      "to":        { "type": "string" },
      "versionId": { "type": "integer" },
      "minScore":  { "type": "number", "minimum": 0, "maximum": 1,
                     "description": "1단계 환각 의심 점수 하한 (높을수록 의심)" },
      "label":     { "type": "string", "enum": ["SUPPORTED","HALLUCINATED","UNVERIFIABLE"] },
      "limit":     { "type": "integer", "minimum": 1, "maximum": 20 }
    },
    "required": ["from", "to"]
  }
}
```

```json
{
  "name": "get_quality_timeseries",
  "description": "지표의 5분 창 품질 시계열을 판정 결과와 함께 반환한다.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "metric":       { "type": "string", "enum": ["quality_score","hallucination_rate","embedding_distance"] },
      "from":         { "type": "string" },
      "to":           { "type": "string" },
      "detectorName": { "type": "string", "enum": ["fixed_threshold","ks_test","embedding_distance"],
                        "description": "생략하면 조사 중인 인시던트의 판정기" }
    },
    "required": ["metric", "from", "to"]
  }
}
```

```json
{
  "name": "get_judge_feedback",
  "description": "트레이스 1건의 1·2단계 검사 결과(점수·라벨·채점 이유·환각 구간)를 반환한다.",
  "inputSchema": {
    "type": "object",
    "properties": {
      "traceId": { "type": "string", "description": "32자 hex 트레이스 ID" }
    },
    "required": ["traceId"]
  }
}
```

**도구별 반환 형식** — Console API 응답 조립을 그대로 쓴다.

| 도구 | 반환 |
| --- | --- |
| `list_version_changes` | `{ changes: [4.3 응답 원소] }` |
| `get_quality_timeseries` | `{ metric, detectorName, windowSizeSec, points: [2.3 `points[]` 원소] }` |
| `compare_versions` | 4.4 응답. `from`·`to`를 생략하면 조회 범위 전체 |
| `search_traces` | `{ traces: [3.2 응답 원소 + questionPreview·answerPreview 300자] }`. `versionId`는 종류(prompt·model·retrieval)를 버전 행에서 찾아 그 열로 거른다 |
| `get_judge_feedback` | `{ traceId, startedAt, questionPreview, answerPreview, evaluations: [3.3 `evaluations[]` 원소] }` |

### 11.3 공통 제약

| 항목 | 규칙 |
| --- | --- |
| 권한 | DB read-only 계정. `INSERT`/`UPDATE`/`DELETE` 시도 시 DB가 거부 |
| 조회 범위 | `[estimated_start_at − 24시간, 조사 시작 시각)`으로 제한 (policies.md 3.5). 요청 기간이 범위를 벗어나면 범위 안으로 잘라 조회하고 결과에 `scope`(실제 조회 기간)를 붙인다. 범위와 겹치지 않거나 범위 밖 트레이스를 지정하면 오류 |
| 결과 크기 | 도구 1회 호출의 반환 크기 상한 32KB(UTF-8 직렬화 기준). 초과 시 목록 뒤쪽 원소부터 빼고 `truncated: true` |
| 본문 길이 | `search_traces`의 질문·응답은 300자로 자른다 |
| 호출 한도 | 조사 1건당 12회 / 토큰 60,000 (policies.md 2.1). 초과 시 규칙 기반 폴백 |
| 기록 | 모든 호출은 `agent_steps`에 순서대로 저장. 화면에 보이지 않는 조사 단계는 존재하지 않는다 |
| 오류 처리 | 도구 오류(입력 검증 실패·범위 밖·대상 없음·DB 오류)는 예외로 올리지 않고 `{ "error": "..." }` 반환 |

---

## 12. RAG 질의 (감시 대상 서비스)

> 이 플랫폼이 감시하는 대상 서비스의 API다. 콘솔이 아니라 트래픽 생성기·주입 실험·시연 클라이언트가 호출한다.

### 12.1 엔드포인트 목록

| Method | URL | 설명 |
| --- | --- | --- |
| POST | `/chat` | 질문 1건에 대해 검색 → 프롬프트 조립 → 생성 |
| POST | `/internal/v1/injections/{runId}` | 주입 회차 실행 시작 (콘솔 전용, 12.3) |

### 12.2 질의

| 항목 | 값 |
| --- | --- |
| **Method / URI** | `POST /chat` |
| **인증** | 없음 (감시 대상 데모 서비스, `RAG_PORT` 외부 공개) |
| **Rate Limit** | 없음 |
| **대응 테이블** | 없음 — 계측 스팬이 Collector → Ingest를 거쳐 `traces`·`spans`에 저장된다 |
| **담당** | `AI-SVC` |

**요청**: `{ "question": string }` — 1~32,000자. 정의되지 않은 필드는 거부한다.

**응답**: `{ "answer": string, "traceId": string }` `200`

- `traceId`는 루트 스팬 `rag.request`의 trace id(hex 32)이며, 수집 후 `traces.trace_id`가 된다.

**오류** (0.5 에러 코드 표)

| 상황 | HTTP | `error` |
| --- | --- | --- |
| `question` 누락·빈 문자열·길이 초과·정의되지 않은 필드 | 400 | `INVALID_REQUEST` (+ `fields`) |
| LLM 4xx(재시도 대상 아님) | 502 | `EXTERNAL_API_ERROR` |
| LLM 429·5xx·타임아웃이 재시도 2회 후에도 실패 | 503 | `EXTERNAL_API_UNAVAILABLE` |
| 그 밖의 내부 오류 | 500 | `INTERNAL_ERROR` |

- 오류 본문에는 코드만 담고 내부 예외 메시지는 넣지 않는다(policies.md 6.3).
- DB·Collector 장애는 응답을 막지 않는다. 버전 등록이나 코퍼스 검색이 불가하면 버전 id 없이, 문맥 없이 응답한다(policies.md 6.2).

### 12.3 주입 회차 실행 시작 (내부)

| 항목 | 값 |
| --- | --- |
| **Method / URI** | `POST /internal/v1/injections/{runId}` |
| **인증** | `X-Internal-Token` 헤더 = `RAG_INTERNAL_TOKEN`. 변수가 비어 있으면 엔드포인트를 열지 않는다(404) |
| **호출자** | 콘솔 `POST /api/v1/injections`(9.2)만 호출한다 |
| **대응 테이블** | `injection_runs`, `injection_events`, `versions`, `version_changes` |
| **담당** | `AI-SVC` |

- 콘솔이 `RUNNING` 회차 행과 예정 이벤트 행을 먼저 만들고 이 엔드포인트를 호출한다. 런타임 설정 교체 대상이 RAG 프로세스 메모리라서 실행은 RAG 안에서 한다(ADR-026).
- 요청 바디 없음. 응답 `202 { "runId", "status": "RUNNING" }` — 회차는 백그라운드로 진행된다.
- 실행 중에는 트래픽 생성기가 시드 순서대로 질문을 보내고(`app.injection.run_id` 부착), 예정 시각마다 설정을 교체해 `version_changes(source=injection)`와 `injection_events.applied_at`을 한 트랜잭션에 기록한다. 끝나면 배포 설정으로 되돌린다.
- RAG가 회차 도중 종료되면 다음 기동 때 남은 `RUNNING` 회차를 `ABORTED`로 닫는다.

**오류**

| 상황 | HTTP | `error` |
| --- | --- | --- |
| `RAG_INTERNAL_TOKEN` 미설정 | 404 | `NOT_FOUND` |
| 토큰 누락·불일치 | 401 | `UNAUTHORIZED` |
| 회차가 없거나 `RUNNING`이 아님 | 404 | `INJECTION_RUN_NOT_FOUND` |
| 이 RAG에서 다른 회차가 실행 중 | 409 | `INJECTION_ALREADY_RUNNING` |
| 버전 미등록(DB 장애로 기동)·질문 집합 파일 없음 | 503 | `INJECTION_UNAVAILABLE` |

---

---

## 13. 원인 분석 에이전트 (내부 전용)

> Drift Monitor가 인시던트 조사를 맡기는 내부 API다. 에이전트 서비스는 읽기 전용 DB 계정만 가지므로 결과를 직접 저장하지 않고 응답으로 돌려준다. 저장·상태 전이·알림은 Drift Monitor가 한다(policies.md 3.5).

### 13.1 엔드포인트 목록

| Method | URL | 설명 |
| --- | --- | --- |
| POST | `/internal/v1/investigations` | 인시던트 1건 조사 실행 (동기) |
| GET | `/health` | 헬스체크 |

### 13.2 조사 실행

| 항목 | 값 |
| --- | --- |
| **Method / URI** | `POST /internal/v1/investigations` |
| **인증** | 없음 — Docker 내부 네트워크 전용(포트 미공개, policies.md 1.5) |
| **대응 테이블** | 읽기만: `version_changes`, `versions`, `quality_windows`, `traces`, `evaluations`, `incidents` |
| **담당** | `AI-SVC` |

**요청 바디**: `{ incidentId, metric, detectorName, detectedAt, estimatedStartAt }` (시각은 ISO 8601 UTC)

**응답 바디 (200)**

| key | 설명 | 타입 | Nullable |
| --- | --- | --- | --- |
| `fallback` | 규칙 기반 결과 여부 | boolean | N |
| `result` | `agent_result` 구조(erd.md `incidents` 비고) | object | N |
| `steps[]` | 도구 호출 기록 `{stepNo, toolName, toolArgs, toolResult, errorMessage, inputTokens, outputTokens, createdAt}` — `agent_steps` 행과 같다 | array | N |

- 상한 도달·결론 검증 실패·LLM 오류·지출 한도도 `200`과 `fallback=true`로 돌려준다. 요청 형식 오류만 `400`이다.
- 호출자는 응답을 받지 못하면(연결 실패·타임아웃 30분) 직접 규칙 기반 결과를 만든다(`fallback_reason=agent_unavailable`·`timeout`).

## 부록

### A. 외부 API 의존 목록

| 외부 서비스 | 용도 | 실패 시 처리 |
| --- | --- | --- |
| Claude API (`POST /v1/messages`) | RAG 응답 생성 | 재시도 2회 → `traces.status='ERROR'` |
| Claude API (`POST /v1/messages`) | 2단계 채점 | 재시도 3회 → 재큐잉. 한도 도달 시 2단계 중단 |
| Claude API (`POST /v1/messages/batches`) | 대량 채점(50% 할인) | 24시간 내 미완료 시 실패 처리 |
| Claude API (`POST /v1/messages`) | 에이전트 추론 | 상한 도달 시 규칙 기반 폴백 |
| 타 제공자 API | 채점 교차 검증(표본 100~200건) | 실패 시 교차 검증만 생략 |
| Slack Incoming Webhook | 인시던트 알림 | 재시도 3회 → `FAILED`. 인시던트 처리는 계속 |

### B. 이벤트 목록

| 이벤트명 | 발행 시점 | 수신 처리 | 경로 |
| --- | --- | --- | --- |
| `trace.ingested.v1` | 트레이스 저장 직후 | 검사 워커가 큐에서 꺼냄 | `eval_jobs` 테이블 |
| `eval.completed.v1` | 1·2단계 결과 저장 | Drift Monitor가 다음 창에서 집계 | DB 폴링 |
| `drift.detected.v1` | 인시던트 생성 | 에이전트 호출 | 함수 직접 호출 |
| `incident.resolved.v1` | 에이전트 결론 저장 | Slack 알림 발송 | `Notifier` |
| `version.changed.v1` | 기동 시 해시 불일치 / 주입 / 콘솔 쓰기 | 변경 이력 기록 | `version_changes` 테이블 |

### C. 상태 전이

```mermaid
stateDiagram-v2
    [*] --> OPEN : 드리프트 판정
    OPEN --> INVESTIGATING : 에이전트 조사 시작
    INVESTIGATING --> RESOLVED : 원인 후보 저장 / 규칙 기반 폴백
    OPEN --> RESOLVED : 연속 2개 창 정상
    OPEN --> DISMISSED : PATCH /incidents/{id}
    INVESTIGATING --> DISMISSED : PATCH /incidents/{id}
    RESOLVED --> [*]
    DISMISSED --> [*]
```

### D. 화면–API 대응표

| 화면 | 담당 | 호출 API |
| --- | --- | --- |
| 로그인 | `AI-SVC` | 1.2, 1.4 |
| 품질 관제 대시보드 | `AI-SVC` | 2.2, 2.3, 2.4, 4.3, 5.2, 9.1 |
| 요청 트레이스 상세 | `AI-SVC` | 3.2, 3.3 |
| 채점자 신뢰도 | `AI-MDL` | 8.2 |
| 인시던트 상세 | `AI-SVC` | 5.3, 5.4, 4.3 |
| 버전별 A/B 비교 | `AI-MDL` | 4.2, 4.4 |
| 2단 검사 라우팅 정책 | `AI-MDL` | 6.1.1, 6.2, 6.3 |
| 알림 설정 | `AI-SVC` | 7.1, 7.2, 7.3 |

---

## 미결정 사항

- [x]  실험 지표(8장) 저장 위치 — 결정: 결과 JSON 파일을 API가 읽는다(8.2 저장 위치). `detector-benchmark` 응답 형식은 아직 정하지 않았다
- [x]  트레이스 본문 1MB 초과 시 `truncated` 처리 — 결정: 수집 단계 상한으로 잘린 값을 저장·반환하고 `truncated`로 표시. 오프셋은 저장된 `answer` 기준(3.3 본문 잘림과 1MB 제한)
- [x]  `keyword` 검색 구현 방식 — 결정: ILIKE 부분 일치(3.2 비고). 느려지면 전문 검색 인덱스 검토
- [ ]  Console API 응답 형식 최종 합의 — 특히 4.4(A/B 비교)와 6.2(시뮬레이션)는 AI-MDL 확정 필요 (담당 `BOTH`, **기한 2026-10-28**)
- [x]  알림 설정 저장 kind — 결정: 별도 kind `notification` (7.2). 워커가 `routing` 최신 변경을 정책 원본으로 읽으므로 섞지 않는다
- [x]  `POST /injections`의 `immediate` 옵션 — 결정: `mode='experiment'`와 함께 오면 400으로 거부한다(9.2). 탐지 지연 측정이 왜곡되기 때문이다

---

end.