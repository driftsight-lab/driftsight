# 환경 변수 설정 가이드

> **최종 수정일**: 2026-11-17
> 

---

## 사용법

```bash
cp .env.example .env
vim .env   # 아래 가이드를 보며 필수 값 입력
chmod 600 .env   # 소유자만 읽기·쓰기 (ADR-021)
```

---

## .env.example 파일

```bash
# ===================================================
# DriftSight-Lab — .env.example
# cp .env.example .env  →  vim .env 에서 값 채우기
# 절대 커밋 금지. 실제 비밀값은 GitHub Secrets에서 관리.
# ===================================================

# 🐳 Docker / Compose

COMPOSE_PROJECT_NAME=driftsight
# COMPOSE_FILE=docker-compose.yml:docker-compose.override.yml  # 로컬 override 시 주석 해제

# 🐘 PostgreSQL

POSTGRES_HOST_PORT=5433
POSTGRES_USER=driftsight
POSTGRES_PASSWORD=                         # 필수 — openssl rand -hex 16
POSTGRES_DB=driftsight
DATABASE_URL=postgresql+asyncpg://driftsight:<PASSWORD>@postgres:5432/driftsight

# 🔭 OpenTelemetry Collector

OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318   # HTTP (gRPC 4317 미사용)
OTEL_SERVICE_NAME=rag-service              # 서비스별로 docker-compose.yml에서 오버라이드

# 🤖 LLM API — Anthropic Claude

ANTHROPIC_API_KEY=                         # 필수 — console.anthropic.com

# 생성(소형) / 채점·에이전트(중형) 등급 분리 (ADR-015)
LLM_GEN_MODEL=claude-haiku-4-5-20251001   # RAG 응답 생성용 (스냅샷 ID로 고정)
LLM_JUDGE_MODEL=claude-sonnet-5-5         # 2단계 채점 + 원인 분석 에이전트용

LLM_TIMEOUT_SECONDS=30                    # RAG 생성 타임아웃
LLM_JUDGE_TIMEOUT_SECONDS=60             # 채점·에이전트 타임아웃 (정책 상한 60s)
LLM_JUDGE_MAX_TOKENS=8192                # 2단계 채점 응답 최대 토큰 (사고 토큰 포함)
LLM_BUDGET_USD=200                        # 지출 한도 — 초과 시 2단계 채점 중단, 1단계 유지

# 🤗 HuggingFace Hub

HF_TOKEN=                         # private 레포 시 필수 — huggingface.co/settings/tokens
HF_HOME=/models/hf-cache          # 컨테이너 내부 캐시 경로 (볼륨 마운트와 일치 필수)

# 1단계 탐지 모델 — SP2에서는 기준선(LettuceDetect), 자체 모델 완성 후 교체 (ADR-027)
DETECTOR_REPO=KRLabsOrg/lettucedect-base-modernbert-en-v1
DETECTOR_REVISION=                         # 필수 — 태그 또는 커밋 해시, main 사용 금지
DETECTOR_FORMAT=onnx-fp32                 # onnx-fp32 | onnx-int8 (INT8은 AI-MDL 변환 후)
DETECTOR_ONNX_DIR=/app/models/lettucedetect-onnx   # 워커가 읽는 ONNX 폴더 (model-registry.md 4장 2-1)

# 임베딩 모델 (CPU 로컬 서빙 — Claude API 불필요)
EMBEDDING_REPO=sentence-transformers/all-MiniLM-L6-v2
EMBEDDING_REVISION=                        # 필수 — 커밋 해시 고정 (model-registry.md 5장 기입)

# 🔍 RAG 서비스 (backend/src/rag/)

RAG_PORT=8000
RAG_CORPUS_PATH=                           # 코퍼스 JSONL (model 파트 prepare_msmarco 출력 corpus.jsonl) — 적재 명령 입력
CONFIGS_DIR=configs                        # 버전 관리 설정 디렉토리 (컨테이너 /app/configs)
RAG_QUESTION_SET_PATH=                     # 주입 트래픽 질문 집합 JSONL (model 파트 prepare_msmarco 출력 questions_eval_v1.jsonl)
RAG_INTERNAL_TOKEN=                        # 콘솔 → RAG 주입 회차 시작 토큰 (32자 이상 무작위). 비우면 주입 실행 비활성

# 📥 Ingest API (backend/src/ingest/)

INGEST_PORT=8001
INGEST_BATCH_SIZE=100

# ⚙️ Worker (backend/src/worker/)

# 2단 라우팅 파라미터 (τ · r)
WORKER_ONNX_THRESHOLD=0.6                  # τ — 1단계 에스컬레이션 임계값. 낮출수록 LLM 비용↑
WORKER_SAMPLE_RATE=0.05                    # r — 2단계 무작위 표본 비율 (0으로 설정 시 누락률 측정 불가)

WORKER_LLM_STAGE_ENABLED=true             # false → 1단계(ONNX)만 실행, 초기 테스트·비용 절감용
WORKER_POLL_INTERVAL_SECONDS=2            # 폴링 간격(초) — 줄이면 지연↓ / DB 부하↑
WORKER_CONCURRENCY=4                       # 동시 워커 수 (서버 RAM 8GB 기준 4 권장)
WORKER_BATCH_WAIT_SECONDS=2               # 배치 대기 상한(초) — 먼저 도달한 조건(시간/건수) 실행
WORKER_BATCH_SIZE=16                       # 배치 최대 건수
WORKER_STALE_LOCK_SECONDS=300              # 검사 작업 점유 만료(초) — 초과 시 PENDING 복귀

# 📉 Drift Monitor (backend/src/drift/)

DRIFT_WINDOW_MINUTES=5                     # 판정 창 크기 (분)
DRIFT_THRESHOLD_RATIO=0.3                  # fixed_threshold 악화 폭 임계값 (baseline 대비 품질 점수 0.3 초과 하락 또는 환각 비율 0.3 초과 상승 시 저하)
DRIFT_INCIDENT_COOLDOWN_MINUTES=15        # 동일 유형 인시던트 중복 방지 쿨다운
DRIFT_NOTIFY_COOLDOWN_MINUTES=30          # 동일 dedup_key 알림 재발송 억제 쿨다운
DRIFT_SETTLE_SECONDS=30                    # 창 종료 후 판정까지 기다리는 정착 지연(초)
DRIFT_DETECTORS=fixed_threshold:quality_score,fixed_threshold:hallucination_rate   # 판정할 판정기:지표 쌍
DRIFT_INCIDENT_DETECTOR=fixed_threshold:quality_score   # 인시던트를 만드는 1쌍 (DRIFT_DETECTORS 중 하나)
DRIFT_KS_ALPHA=0.01                        # ks_test 판정기의 유의수준(0~1, 양 끝 제외) — 단측 KS 검정 p < α이면 저하
DRIFT_EMBEDDING_THRESHOLD=                 # embedding_distance 판정기를 켤 때만 필수 — 코사인 거리 임계값(0~2)
CONSOLE_PUBLIC_URL=http://localhost:3000   # 알림 본문의 콘솔 링크 기준 주소 (브라우저에서 여는 프론트엔드 주소)
AGENT_URL=http://agent:8004                # 원인 분석 에이전트 내부 주소 — 비우면 규칙 기반 결과로 닫는다

# 🕵️ Agent (backend/src/agent/)

AGENT_PORT=8004
AGENT_DB_DSN=postgresql+asyncpg://driftsight_ro:<PASSWORD>@postgres:5432/driftsight  # 읽기 전용 계정 필수
AGENT_MAX_CALLS=12                         # 도구 호출 상한 — 초과 시 규칙 기반 결과로 대체
AGENT_MAX_TOKENS=60000                     # 토큰 소비 상한

# 🖥️ Console (backend/src/console/)

CONSOLE_PORT=8002
CONSOLE_SECRET_KEY=                        # 필수 — openssl rand -hex 32 (32자 이상)
CONSOLE_ADMIN_USERNAME=admin                # 시드 계정 아이디 — 영문 소문자·숫자·_ 3~50자
CONSOLE_ADMIN_DISPLAY_NAME=                # 선택 — 화면 표시 이름
CONSOLE_ADMIN_PASSWORD=                    # 필수 — 12자 이상 권장
RAG_INTERNAL_URL=http://rag:8000           # 주입 회차 시작 시 콘솔이 호출할 RAG 주소 (RAG_INTERNAL_TOKEN은 RAG 절과 같은 값)
EXPERIMENT_RESULTS_DIR=docs/experiments/results   # 실험 지표 결과 파일 디렉터리 (컨테이너 /app/experiment-results)

# 🌐 Frontend (Next.js)

FRONTEND_PORT=3000
NEXT_PUBLIC_API_URL=/api/v1               # NEXT_PUBLIC_ 접두사 → 브라우저 노출. 비밀값 입력 금지
                                           # 브라우저 → Next.js rewrite → console-api 프록시 경로

# 📊 Grafana

GRAFANA_PORT=3001
GF_SECURITY_ADMIN_PASSWORD=                # 필수

# 🔔 Slack 알림 (ADR-011)

# 두 채널을 분리한다. 섞이면 시연 중 운영 경보가 품질 알림처럼 보인다. (텔레메트리 문서 7.2)
SLACK_WEBHOOK_URL_QUALITY=                 # 필수 — 품질 드리프트 경보 (#quality)
SLACK_WEBHOOK_URL_OPS=                     # 권장 — 운영 이상 경보 (#ops). 없으면 QUALITY URL과 동일값 사용

# ☁️ 운영 서버 (Vultr) — 로컬 개발 시 불필요

VULTR_SERVER_IP=
IMAGE_TAG=latest                           # GHCR 이미지 태그 (운영에서는 sha-<커밋> 고정 권장)
```

---

## 섹션별 설명

### 🐳 Docker / Compose

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `COMPOSE_PROJECT_NAME` | `driftsight` | 컨테이너·볼륨 이름에 붙는 prefix. 변경 불필요. |

```bash
# 로컬 개발 시 override 파일을 자동 로드하려면 주석 해제
# COMPOSE_FILE=docker-compose.yml:docker-compose.override.yml
```

> 운영 서버에서는 위 줄을 주석 처리 상태로 유지한다.
> 

---

### 🐘 PostgreSQL

| 변수 | 기본값 | 필수 | 설명 |
| --- | --- | --- | --- |
| `POSTGRES_HOST_PORT` | `5433` | — | 로컬 PC에서 접속할 포트 (컨테이너 내부는 5432 고정) |
| `POSTGRES_USER` | `driftsight` | — | DB 사용자명. 변경 불필요. |
| `POSTGRES_PASSWORD` | *(비어 있음)* | **필수** | DB 비밀번호. 비워 두면 Compose 시작 거절. |
| `POSTGRES_DB` | `driftsight` | — | DB 이름. 변경 불필요. |
| `DATABASE_URL` | `postgresql+asyncpg://driftsight:<PASSWORD>@postgres:5432/driftsight` | **필수** | `<PASSWORD>` 자리를 `POSTGRES_PASSWORD` 값으로 교체. |

**비밀번호 생성 예시:**

```bash
openssl rand -hex 16
# 예: a3f8c21d9b704e56...
```

---

### 🔭 OpenTelemetry Collector

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `http://otel-collector:4318` | SDK가 스팬을 전송할 Collector **HTTP** 엔드포인트. gRPC(4317)는 미설정. |
| `OTEL_SERVICE_NAME` | `rag-service` | 스팬에 붙는 서비스 이름 태그. `docker-compose.yml`에서 서비스별로 오버라이드. |

> 이 값들은 `docker-compose.yml`에서 서비스별 `environment`로 오버라이드된다. `.env`에서 직접 변경해도 docker-compose가 최종 override 값을 사용한다.
> 

---

### 🤖 LLM API — Anthropic Claude

| 변수 | 기본값 | 필수 | 설명 |
| --- | --- | --- | --- |
| `ANTHROPIC_API_KEY` | *(비어 있음)* | **필수** | RAG 응답 생성·2단계 채점·에이전트 전 기능에 사용. |
| `LLM_GEN_MODEL` | `claude-haiku-4-5-20251001` | — | RAG 응답 생성용 **소형** 모델 (ADR-015). 날짜 붙은 스냅샷 ID로 고정해 모델 변경을 버전 이력으로만 일으킨다 (ADR-005). |
| `LLM_JUDGE_MODEL` | `claude-sonnet-5-5` | — | 2단계 채점 + 원인 분석 에이전트용 **중형** 모델 (ADR-015). 단가표(`configs/pricing/`)에 있어야 기동한다. `claude-sonnet-4-5`는 지원 종료로 교체했다. |
| `LLM_TIMEOUT_SECONDS` | `30` | — | RAG 생성 API 호출 타임아웃(초). |
| `LLM_JUDGE_TIMEOUT_SECONDS` | `60` | — | 채점·에이전트 API 호출 타임아웃(초). 정책 상한값. |
| `LLM_JUDGE_MAX_TOKENS` | `8192` | — | 2단계 채점 1회의 최대 출력 토큰. 채점 모델은 기본으로 사고 과정을 거치므로 그 토큰도 이 한도에 포함된다. 부족하면 JSON이 잘려 파싱 실패로 이어진다. |
| `LLM_BUDGET_USD` | `200` | — | LLM 총 지출 한도(달러). 워커가 배치마다 기록된 비용 합계(트레이스 생성 비용 + 2단계 채점 비용)와 비교해, 도달하면 2단계 채점만 멈추고 1단계는 유지한다 (정책 6.2). |

**API 키 발급:**

1. console.anthropic.com 로그인
2. **API Keys → Create Key**
3. 생성된 키를 복사해 `.env`에 입력

> API 키는 생성 직후 한 번만 표시된다. 반드시 즉시 복사할 것.
> 

**모델 등급 분리 이유 (ADR-015):**

- 생성(소형)과 채점(중형)을 분리해 채점자 편향을 줄이고 비용을 최적화한다.
- 두 변수를 하나로 합치지 않는다.

---

### 🤗 HuggingFace Hub

| 변수 | 기본값 | 필수 | 설명 |
| --- | --- | --- | --- |
| `HF_TOKEN` | *(비어 있음)* | 조건부 | private 레포는 필수. public 레포는 불필요. |
| `HF_HOME` | `/models/hf-cache` | — | 컨테이너 내부 모델 캐시 경로. 볼륨 마운트 경로와 일치해야 함. |
| `DETECTOR_REPO` | `KRLabsOrg/lettucedect-base-modernbert-en-v1` | — | 1단계 탐지 모델 HF 레포 ID. SP2는 LettuceDetect 기준선, 자체 모델 완성 후 교체 (ADR-027). |
| `DETECTOR_REVISION` | *(비어 있음)* | **필수** | 태그 또는 커밋 해시. **`main` 사용 금지** (model-registry.md 1장). |
| `DETECTOR_FORMAT` | `onnx-fp32` | — | 서빙 형식. `onnx-fp32` / `onnx-int8` 중 선택 (ADR-023). INT8 모델은 `AI-MDL` 변환 후 전환. `evaluator_key`에 들어간다. |
| `DETECTOR_ONNX_DIR` | `/app/models/lettucedetect-onnx` | — | 워커가 적재하는 ONNX 폴더(`model.onnx`·토크나이저). HF에 ONNX가 없는 기준선은 `model-registry.md` 4장 2-1 절차로 반입. |
| `EMBEDDING_REPO` | `sentence-transformers/all-MiniLM-L6-v2` | — | 임베딩 모델 HF 레포 ID. CPU 서빙, 별도 API 비용 없음. |
| `EMBEDDING_REVISION` | *(비어 있음)* | **필수** | 임베딩 모델 고정 리비전. `model-registry.md` 5장 표에 기입. |

**리비전 고정 원칙 (model-registry.md 1장):**

- 외부 모델이 업데이트되면 1단계 점수 분포가 바뀐다.
- 이 시스템은 "변경으로 인한 품질 저하"를 탐지하는데, 스스로 리비전 미고정으로 변화를 일으키면 탐지 신뢰성이 무너진다.

**SP2 워커 구현 전 필수 작업:**

```bash
# 두 모델의 고정 리비전을 확인해 model-registry.md 5장 표와 .env에 모두 기입
pip install huggingface_hub
python -c "from huggingface_hub import model_info; print(model_info('KRLabsOrg/lettucedect-base-modernbert-en-v1').sha)"
python -c "from huggingface_hub import model_info; print(model_info('sentence-transformers/all-MiniLM-L6-v2').sha)"
```

**토큰 발급:**

1. huggingface.co/settings/tokens
2. **New token → Role: Read** 로 생성

---

### 🔍 RAG 서비스 (`backend/src/rag/`)

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `RAG_PORT` | `8000` | RAG 서비스가 바인딩할 포트. 외부 공개. |
| `RAG_CORPUS_PATH` | *(비어 있음)* | 코퍼스 JSONL 경로. 코퍼스 적재 명령(`python -m src.rag.index_corpus`)이 읽어 `corpus_chunks`(pgvector)에 저장한다. 서비스 기동에는 필요 없다. |
| `CONFIGS_DIR` | `configs` | 버전 관리 설정(`configs/`) 경로. 기동 시 버전 등록과 프롬프트·모델·검색 설정 로드에 쓴다. 워커는 채점 프롬프트(`prompts/judge-v1.md`)·단가표·생성 모델 설정을 읽는다. |
| `RAG_QUESTION_SET_PATH` | *(비어 있음)* | 주입 트래픽 생성기가 읽는 질문 집합 JSONL(`question` 필드). 시나리오 `traffic.question_set`(`msmarco_eval_v1`)에 해당하는 파일이다. 없으면 주입 회차를 시작하지 않는다(503). |
| `RAG_INTERNAL_TOKEN` | *(비어 있음)* | **비밀값.** 콘솔이 RAG의 내부 엔드포인트(`POST /internal/v1/injections/{runId}`)로 주입 회차를 시작할 때 보내는 공유 토큰(`X-Internal-Token`). RAG 포트가 외부에 열려 있어 토큰으로 막는다(ADR-026). 비우면 엔드포인트가 없는 것과 같다(404). RAG와 콘솔에 같은 값을 넣는다. |
| `GIT_COMMIT` | *(빌드 시 주입)* | 배포 커밋 SHA(40자리). CD가 이미지 빌드 인자로 넣고, 버전 등록 시 `versions`·`version_changes.git_commit`에 기록한다. `.env`에 넣지 않는다. |

---

### 📥 Ingest API (`backend/src/ingest/`)

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `INGEST_PORT` | `8001` | OTel 스팬 수신 API 포트. **Docker 내부 네트워크 전용** — 외부 미노출. |
| `INGEST_BATCH_SIZE` | `100` | 한 번에 DB에 저장할 스팬 최대 개수. 너무 크면 메모리 압박. |

---

### ⚙️ Worker (`backend/src/worker/`)

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `WORKER_ONNX_THRESHOLD` | `0.6` | **τ** — 1단계 ONNX 추론 에스컬레이션 임계값. 이 값 **이상**이면 2단계 LLM 검사로 넘어간다. 낮출수록 더 많이 LLM 검사 → 비용 증가. |
| `WORKER_SAMPLE_RATE` | `0.05` | **r** — 2단계 무작위 표본 비율. `0`으로 설정하면 누락률(miss rate) 측정 불가. |
| `WORKER_LLM_STAGE_ENABLED` | `true` | `false`로 설정하면 1단계 ONNX만 실행 (LLM 비용 없음). 초기 테스트 시 유용. |
| `WORKER_POLL_INTERVAL_SECONDS` | `2` | 작업 대기열 폴링 간격(초). 줄이면 레이턴시↓, DB 부하↑. |
| `WORKER_CONCURRENCY` | `4` | 동시 처리 워커 수. 서버 RAM **8GB** 기준 4 권장. mem_limit 1536m 고려. |
| `WORKER_BATCH_WAIT_SECONDS` | `2` | 배치 대기 상한(초). 2초 또는 BATCH_SIZE 건 중 먼저 도달한 조건에서 추론 실행 (정책 TTL 표). |
| `WORKER_BATCH_SIZE` | `16` | 한 번에 ONNX 추론할 최대 건수. |
| `WORKER_STALE_LOCK_SECONDS` | `300` | 검사 작업 점유 만료(초). `locked_at`이 이 시간을 넘긴 `RUNNING` 작업은 `PENDING`으로 되돌린다 (정책 TTL 표). |

> **라우팅 τ·r (정책 3.2)**: `WORKER_ONNX_THRESHOLD`·`WORKER_SAMPLE_RATE`는 초기값이다. 콘솔에서 라우팅 정책을 적용해 `version_changes`(kind=`routing`)가 생기면 그 값이 우선하고, 워커는 배치마다 다시 읽는다. 범위(0.0~1.0) 밖이면 기동이 중단되고, `WORKER_SAMPLE_RATE=0`이면 기동 시 경고를 남긴다.
> 

> **불변식 (정책 2.2)**: `WORKER_BATCH_WAIT_SECONDS` < `DRIFT_WINDOW_MINUTES`(초 환산), `WORKER_STALE_LOCK_SECONDS` > `max(LLM_TIMEOUT_SECONDS, LLM_JUDGE_TIMEOUT_SECONDS)` 를 항상 만족해야 한다. 위반 시 기동이 중단된다.
> 

**임계값(τ) 조정 가이드:**

```
WORKER_ONNX_THRESHOLD 0.4 → 더 많이 잡힘, 비용↑, 오탐↑
WORKER_ONNX_THRESHOLD 0.6 → 기본값 (권장)
WORKER_ONNX_THRESHOLD 0.8 → 더 적게 잡힘, 비용↓, 미탐↑
```

평가셋 실험 결과(`docs/experiments/results/`)를 보고 최적값을 결정한다.

**표본 비율(r) 주의사항:**

- `WORKER_SAMPLE_RATE=0`으로 설정하면 2단계 무작위 표본이 없어 누락률(miss rate) 추정이 불가능하다.
- 콘솔 라우팅 정책 화면은 이 경우 경고를 표시하고 한 번 더 확인받는다 (API 명세서 6.3).

---

### 📉 Drift 판정 (`backend/src/drift/`)

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `DRIFT_WINDOW_MINUTES` | `5` | 드리프트 판정 시간 창(분). 이 기간 내 데이터를 집계해 이상 비율 계산. |
| `DRIFT_THRESHOLD_RATIO` | `0.3` | `fixed_threshold` 판정기의 악화 폭 임계값(0~1). baseline(최근 정상 창 12개) 평균 대비 `quality_score`가 이 값보다 크게 떨어지거나 `hallucination_rate`가 이 값보다 크게 오르면 저하로 판정한다. 값이 `quality_windows.detector_config`에 함께 기록된다. 다른 판정기에는 쓰이지 않는다. |
| `DRIFT_INCIDENT_COOLDOWN_MINUTES` | `15` | 동일 유형 인시던트 중복 생성 방지 쿨다운(분). |
| `DRIFT_NOTIFY_COOLDOWN_MINUTES` | `30` | 동일 `dedup_key` 알림 재발송 억제 쿨다운(분) (정책 TTL 표). |
| `DRIFT_SETTLE_SECONDS` | `30` | 창이 닫힌 뒤 판정까지 기다리는 시간(초). 창 종료 직전 요청의 1단계 검사가 끝나기를 기다린다. 창 길이보다 짧아야 한다. 1단계 처리량이 낮아 검사가 밀리면 늘린다 (정책 3.4 판정 시점). |
| `DRIFT_DETECTORS` | `fixed_threshold:quality_score,fixed_threshold:hallucination_rate` | 판정할 `판정기:지표` 쌍 목록(쉼표 구분). 쌍마다 `quality_windows`에 1행씩 기록한다. 판정기는 `fixed_threshold`·`ks_test`·`embedding_distance`, 지표는 `quality_score`·`hallucination_rate`·`embedding_distance`. 구현체가 등록되지 않은 판정기를 넣으면 기동이 멈춘다. |
| `DRIFT_INCIDENT_DETECTOR` | `fixed_threshold:quality_score` | 인시던트를 만드는 1쌍. `DRIFT_DETECTORS`에 있어야 한다. 나머지 쌍은 기록만 한다 (정책 3.4). |
| `DRIFT_KS_ALPHA` | `0.01` | `ks_test` 판정기의 유의수준 α(0과 1 사이, 양 끝 제외). baseline(최근 정상 창 12개) 점수와 현재 창 점수의 단측 KS 검정 p값이 α보다 작으면 저하로 판정한다. 범위를 벗어나면 기동이 멈춘다. 값이 `quality_windows.detector_config`에 함께 기록된다. 초기값이며 과제 C 실험 결과로 조정한다. |
| `DRIFT_EMBEDDING_THRESHOLD` | *(없음)* | **조건부 필수.** `embedding_distance` 판정기의 코사인 거리 임계값(0~2). 이 판정기를 `DRIFT_DETECTORS`에 넣으면 필수이고, 비어 있으면 기동이 멈춘다. 값은 정상 구간 분위수 보정(과제 C) 결과로 정하며 문서에 정해진 값은 없다. 예: `DRIFT_DETECTORS=fixed_threshold:quality_score,ks_test:quality_score,embedding_distance:embedding_distance`. Drift Monitor는 `EMBEDDING_REPO`·`EMBEDDING_REVISION`(🤗 HuggingFace Hub)으로 워커와 같은 임베딩 모델 이름을 만들어 그 임베딩끼리만 비교한다. |
| `CONSOLE_PUBLIC_URL` | `http://localhost:3000` | Slack 알림 본문의 인시던트 링크(`{주소}/incidents?id=...`) 기준 주소. 알림을 받는 사람이 브라우저로 여는 프론트엔드 주소를 넣는다. |
| `AGENT_URL` | (compose: `http://agent:8004`) | 원인 분석 에이전트 내부 조사 API 주소(api.md 13). Drift Monitor가 인시던트 조사를 맡기고 결과를 저장한 뒤 알린다. 비어 있거나 응답이 없으면 규칙 기반 결과(직전 변경 지목)로 닫는다 (정책 3.5). |

**설정 판단 기준:**

| 상황 | 권장 조정 |
| --- | --- |
| 테스트 환경 (빠른 피드백) | `DRIFT_WINDOW_MINUTES=1`, `DRIFT_THRESHOLD_RATIO=0.1` |
| 운영 환경 (노이즈 줄이기) | `DRIFT_WINDOW_MINUTES=10`, `DRIFT_THRESHOLD_RATIO=0.4` |

> **불변식 (정책 2.2)**: `DRIFT_INCIDENT_COOLDOWN_MINUTES` ≥ `DRIFT_WINDOW_MINUTES`, `DRIFT_NOTIFY_COOLDOWN_MINUTES` ≥ `DRIFT_WINDOW_MINUTES` 를 항상 만족해야 한다. 위반 시 동일 인시던트·알림이 창마다 중복 생성될 수 있으며, 기동이 중단된다.
> 

---

### 🕵️ Agent (`backend/src/agent/`)

| 변수 | 기본값 | 필수 | 설명 |
| --- | --- | --- | --- |
| `AGENT_PORT` | `8004` | — | 원인 분석 에이전트 API 포트. |
| `AGENT_DB_DSN` | `postgresql+asyncpg://driftsight_ro:<PASSWORD>@postgres:5432/driftsight` | **필수** | 에이전트가 쓰는 **읽기 전용** DB 계정(`driftsight_ro`) DSN. `<PASSWORD>` 교체 필요. 같은 계정을 실험 분석 덤프도 쓴다(아래 🧪 실험 스크립트). |
| `AGENT_MAX_CALLS` | `12` | — | 도구 호출 상한. 초과 시 규칙 기반 결과(`agent_fallback=true`)로 대체 (정책 3.5). |
| `AGENT_MAX_TOKENS` | `60000` | — | 토큰 소비 상한. 초과 시 동일하게 폴백. |

에이전트는 채점과 같은 `LLM_JUDGE_MODEL`(중형, ADR-015)·`ANTHROPIC_API_KEY`·`LLM_BUDGET_USD`를 쓰고, 시스템 프롬프트는 `CONFIGS_DIR`의 `agent/rca-v1.md`, 단가는 `pricing/`에서 읽는다. `ANTHROPIC_API_KEY`가 비어 있으면 LLM 없이 규칙 기반 결과만 돌려준다. 에이전트 비용은 지출 한도 합계에 들어간다(정책 3.8).

> Agent는 DB를 **조회 전용**으로만 접근해야 한다. 쓰기 권한이 있는 계정을 절대 사용하지 않는다 (ADR-007). 조사 결과·도구 호출 기록 저장은 Drift Monitor가 한다(api.md 13).
`driftsight_ro` 계정은 Alembic 마이그레이션(`agent read-only role`)이 만든다. 역할은 `public` 스키마 SELECT만 가지며, 마이그레이션 실행 시 `AGENT_DB_DSN`이 있으면 그 비밀번호로 로그인을 허용한다(없으면 NOLOGIN).
> 

실험 분석 덤프 스크립트(`model/`)도 이 계정을 함께 쓴다. 덤프는 `SELECT`만 실행하고 트랜잭션을 READ ONLY로 열어 쓰기 권한이 필요 없다. 그래서 덤프용 비밀번호는 `AGENT_DB_DSN`의 비밀번호와 같다.

---

### 🧪 실험 스크립트 (`model/`)

과제 C·D 오프라인 평가 스크립트(`model/src/evaluate/`)가 로컬 DB에서 주입 실험 회차 데이터를 덤프할 때 쓰는 접속 변수다. 스크립트는 셸 환경 변수만 읽는다. `.env`를 불러오지 않고 compose 서비스도 아니므로 `.env`·`.env.example`에는 넣지 않는다.

| 변수 | 기본값 | 필수 | 설명 |
| --- | --- | --- | --- |
| `EXPERIMENT_DB_DSN` | *(없음)* | 덤프 시 **필수** | 읽기 전용 계정 `driftsight_ro`의 DSN. 형식 `postgresql://driftsight_ro:<PASSWORD>@localhost:5433/driftsight`. `postgresql+asyncpg://` 형식도 받는다. `5433`은 `POSTGRES_HOST_PORT` 기본값이다. |

```bash
# model/ 에서, 비밀번호는 별도 터미널에서 입력한다 (파일·셸 기록에 남기지 않는다)
read -rs -p "driftsight_ro password: " PW; echo
export EXPERIMENT_DB_DSN="postgresql://driftsight_ro:${PW}@localhost:5433/driftsight"
uv run python -m src.evaluate.drift_export --config configs/drift/c_offline.yaml
unset PW EXPERIMENT_DB_DSN
```

- 덤프가 읽는 테이블: `injection_runs`·`injection_events`·`traces`·`evaluations`·`version_changes`·`quality_windows`·`embeddings`·`incidents`·`agent_steps`. `driftsight_ro`는 `public` 스키마 전체에 SELECT만 있어(기본 권한 포함) 새 테이블도 따로 권한을 주지 않는다.
- 쓰기 권한이 있는 `DATABASE_URL` 계정은 쓰지 않는다 (ADR-007과 같은 원칙).

---

### 🖥️ Console (`backend/src/console/`)

| 변수 | 기본값 | 필수 | 설명 |
| --- | --- | --- | --- |
| `CONSOLE_PORT` | `8002` | — | 관제 콘솔 백엔드 API 포트. frontend 프록시를 통해서만 접근. |
| `CONSOLE_SECRET_KEY` | *(비어 있음)* | **필수** | 세션 토큰 해시 키. 최소 32자 이상 랜덤 문자열. DB에는 토큰의 HMAC-SHA256 값만 저장한다. 바꾸면 기존 세션이 모두 무효가 된다. |
| `CONSOLE_ADMIN_USERNAME` | `admin` | — | 시드 계정 아이디. 이메일은 수집하지 않는다(policies.md 1.1). |
| `CONSOLE_ADMIN_DISPLAY_NAME` | *(비어 있음)* | — | 시드 계정 표시 이름. |
| `CONSOLE_ADMIN_PASSWORD` | *(비어 있음)* | **필수** | 시드 계정 비밀번호. 12자 이상. 시드 스크립트 실행 시에만 읽는다. |
| `RAG_INTERNAL_URL` | `http://rag:8000` | — | 콘솔이 주입 회차를 시작할 때 호출하는 RAG 주소(api.md 12.3). |
| `RAG_INTERNAL_TOKEN` | *(비어 있음)* | — | RAG 절과 같은 값. 콘솔에 없으면 주입 실행 API가 `503 INJECTION_UNAVAILABLE`을 돌려준다. 시나리오 목록·회차 조회는 그대로 동작한다. |
| `CONFIGS_DIR` | `configs` | — | 콘솔은 `configs/scenarios/`의 시나리오 파일과 검증용 프롬프트·모델 목록을 읽는다. |
| `EXPERIMENT_RESULTS_DIR` | `docs/experiments/results` | — | 실험 지표 API(api.md 8.2)가 읽는 결과 파일 디렉터리. 채점자 신뢰도는 `B/{YYYYMMDD}-judge-reliability-{실험명}-s{seed}/metrics.json`을 읽는다. compose는 읽기 전용으로 마운트한다. |
| `WORKER_ONNX_THRESHOLD` · `WORKER_SAMPLE_RATE` | `0.6` · `0.05` | — | Worker 절과 같은 값. 콘솔에서 라우팅 정책을 바꾼 이력이 없을 때 현재 정책 조회(api.md 6.1.1)가 이 초기값을 돌려준다. 이력이 있으면 `versions`(kind=`routing`)가 우선한다(policies.md 3.2). |
| `CONSOLE_PUBLIC_URL` | `http://localhost:3000` | — | Drift Monitor 절과 같은 값. 알림 미리보기(api.md 7.3)의 인시던트 링크 기준 주소. |
| `SLACK_WEBHOOK_URL_QUALITY` | *(비어 있음)* | — | Drift Monitor 절과 같은 값. 콘솔은 설정 여부(`webhookConfigured`)만 응답하고 URL은 내보내지 않는다. 콘솔은 발송하지 않는다. |

**시드 계정 생성·비활성화** (회원가입 없음, policies.md 1.1):

```bash
cd backend
uv run python -m src.console.seed                  # 없으면 생성, 비밀번호가 바뀌었으면 갱신 + 전체 세션 폐기
uv run python -m src.console.seed --disable admin  # 비활성화 + 전체 세션 폐기(같은 트랜잭션)
```

**Secret Key 생성:**

```bash
openssl rand -hex 32
# 예: 7f3a9b2c4d1e8f6a...
```

---

### 🌐 Frontend (Next.js)

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `FRONTEND_PORT` | `3000` | Next.js 서버 포트. |
| `NEXT_PUBLIC_API_URL` | `/api/v1` | 프론트엔드 API 클라이언트 기본 URL. `next.config.ts`의 rewrite가 `/api/*`를 console-api로 프록시한다. |

> `NEXT_PUBLIC_` 접두사가 붙은 변수는 **브라우저에 노출**된다. 비밀값을 절대 넣지 않는다.
로컬·운영 모두 `/api/v1`(상대 경로)을 기본값으로 사용한다. Next.js rewrite가 내부적으로 console-api로 전달한다 (ADR-018).
> 

---

### 📊 Grafana

| 변수 | 기본값 | 필수 | 설명 |
| --- | --- | --- | --- |
| `GRAFANA_PORT` | `3001` | — | Grafana 웹 UI 포트. |
| `GF_SECURITY_ADMIN_PASSWORD` | *(비어 있음)* | **필수** | Grafana 관리자(`admin`) 계정 비밀번호. |

접속: `http://localhost:3001` → ID: `admin` / PW: 설정한 비밀번호

---

### 🔔 Slack 알림 (`backend/src/drift/`, ADR-011)

| 변수 | 기본값 | 필수 | 설명 |
| --- | --- | --- | --- |
| `SLACK_WEBHOOK_URL_QUALITY` | *(비어 있음)* | **필수** | 품질 드리프트 경보 채널 (`#quality`). 비어 있으면 Drift Monitor가 경고를 남기고 알림 없이 동작한다(인시던트는 정상 생성, 정책 3.6). |
| `SLACK_WEBHOOK_URL_OPS` | *(비어 있음)* | 권장 | 운영 이상 경보 채널 (`#ops`). 없으면 `QUALITY` URL 재사용. |

> **두 채널을 반드시 분리한다.** 섞이면 시연 중 운영 경보가 품질 알림처럼 보인다 (텔레메트리 문서 7.2).
Webhook URL은 유출 시 누구나 메시지를 발송할 수 있으므로 비밀값으로 취급한다 (ADR-021).
> 

---

### ☁️ 운영 서버 (Vultr) — 로컬 개발 시 불필요

| 변수 | 설명 |
| --- | --- |
| `VULTR_SERVER_IP` | Vultr 서버 퍼블릭 IP. CD 워크플로우 SSH 접속에 사용. |
| `IMAGE_TAG` | GHCR에서 Pull할 이미지 태그 (기본: `latest`). 운영에서는 `sha-<커밋>` 고정 권장. |

---

## 필수 값 체크리스트

`.env`를 채운 뒤 아래 항목이 모두 입력됐는지 확인한다.

```bash
# 빈 값이 있으면 출력됨
grep -E "^(POSTGRES_PASSWORD|ANTHROPIC_API_KEY|CONSOLE_SECRET_KEY|CONSOLE_ADMIN_PASSWORD|GF_SECURITY_ADMIN_PASSWORD|SLACK_WEBHOOK_URL_QUALITY|DETECTOR_REVISION|EMBEDDING_REVISION)=" .env | grep "=$"
```

출력이 없으면 모든 필수 값이 채워진 것이다.

| 변수 | 비워두면 발생하는 문제 |
| --- | --- |
| `POSTGRES_PASSWORD` | `docker compose up` 시작 거절 |
| `ANTHROPIC_API_KEY` | RAG 생성·2단계 LLM 검사·에이전트 기능 전면 불가 |
| `CONSOLE_SECRET_KEY` | 콘솔 API 기동 거절 → 로그인 불가 |
| `CONSOLE_ADMIN_PASSWORD` | 관제 콘솔 초기 계정 생성 실패 |
| `GF_SECURITY_ADMIN_PASSWORD` | Grafana 기본 비밀번호(`admin`)로 노출 |
| `SLACK_WEBHOOK_URL_QUALITY` | 드리프트 경보 미발송 — 시연 중 알림 흐름 단절 |
| `DETECTOR_REVISION` | 워커 기동 시 `main` 수신 → 리비전 미고정, 점수 분포 언제든 변동 가능 |
| `EMBEDDING_REVISION` | 동일 — 임베딩 결과 재현 불가, 드리프트 탐지 신뢰성 저하 |

---

## GitHub Secrets 관리

운영 배포에 필요한 비밀값은 `.env`가 아닌 **GitHub Secrets**에서 관리한다.
CD 파이프라인이 서버 접속 시 Secrets에서 값을 읽어 SCP로 서버의 `.env`에 써넣는다 (ADR-021).

**등록 위치:** GitHub 저장소 → Settings → Secrets and variables → Actions

| GitHub Secret 이름 | 대응 변수 |
| --- | --- |
| `ANTHROPIC_API_KEY` | `ANTHROPIC_API_KEY` |
| `HF_TOKEN` | `HF_TOKEN` |
| `VULTR_SSH_KEY` | 서버 SSH 비밀키 전체 내용 (ADR-020) |
| `VULTR_SERVER_IP` | `VULTR_SERVER_IP` |
| `CONSOLE_SECRET_KEY` | `CONSOLE_SECRET_KEY` |
| `CONSOLE_ADMIN_PASSWORD` | `CONSOLE_ADMIN_PASSWORD` |
| `POSTGRES_PASSWORD` | `POSTGRES_PASSWORD` |
| `GF_SECURITY_ADMIN_PASSWORD` | `GF_SECURITY_ADMIN_PASSWORD` |
| `SLACK_WEBHOOK_URL_QUALITY` | `SLACK_WEBHOOK_URL_QUALITY` |
| `SLACK_WEBHOOK_URL_OPS` | `SLACK_WEBHOOK_URL_OPS` |
| `GHCR_TOKEN` | GHCR 이미지 Push·Pull용 GitHub PAT |

**배포 스위치:** CD의 서버 배포 잡은 저장소 Variables의 `DEPLOY_ENABLED`가 `true`일 때만 실행된다. 등록 위치는 같은 화면의 **Variables** 탭이다. 서버와 `VULTR_*` Secrets를 등록한 뒤 켠다(SP3).

---

## 메모

- `.env`는 절대 커밋하지 않는다. `.gitignore`에 이미 등록됨.
- `.env.example`에 새 변수를 추가할 때는 이 문서도 함께 업데이트한다.
- `AGENT_MAX_CALLS` · `AGENT_MAX_TOKENS` · `LLM_BUDGET_USD`는 정책 문서 8장과 항상 동기화한다. 코드 하드코딩 금지.
- 모델 리비전(`DETECTOR_REVISION`, `EMBEDDING_REVISION`)은 SP2 워커 구현 **전**에 반드시 채운다.
- 서버의 `.env` 파일 권한은 `chmod 600`으로 설정한다 (ADR-021).
- 정책 2.2의 설정 관계 불변식 4종(배치 대기 < 판정 창, 인시던트·알림 쿨다운 ≥ 판정 창, 점유 만료 > LLM 타임아웃)은 backend 기동 시 설정 검증에서 확인하고, 위반 시 기동을 중단한다.

---

end.