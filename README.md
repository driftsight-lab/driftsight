<div align="center">
  <h1>🔭 DriftSight</h1>
  <p><strong>LLM 서비스의 모든 응답을 저비용으로 전수 감시하고, 품질을 떨어뜨린 변경을 근거와 함께 지목합니다</strong></p>
</div>

---

<a id="project-overview"></a>

## 프로젝트 소개

LLM 서비스의 품질 저하는 오류 없이 발생합니다. HTTP 200을 반환하고 지연도 정상인 상태에서 응답 내용의 품질만 떨어지는 문제를 기존 APM으로는 탐지할 수 없습니다.

이 플랫폼은 **경량 모델 전수 검사 + LLM 선별 검사의 2단 구조**로 감시 비용을 낮추고, 요청마다 프롬프트·모델·검색 설정 버전을 계측해 품질 저하와 원인 변경을 자동으로 연결합니다.

### 핵심 목표

| 목표 | 성공 기준 |
|---|---|
| 품질 저하 탐지 | 주입 시나리오 5종 모두 탐지, 정상 구간 오탐 횟수 보고 |
| 검사 비용 절감 | LLM 단독 전수 채점 대비 비용 절감률·정확도 유지율·누락률을 τ·r 격자에서 측정 |
| 원인 변경 지목 | 주입 변경 기준 Top-1·Top-3 정확도가 규칙 기반 기준선(직전 변경 지목)보다 높다 |
| 채점 신뢰도 | MT-Bench 사람 평가와의 일치율·Cohen's kappa 보고 |
| 탐지 모델 효율 | 최적화 전후 CPU p95 지연·모델 크기 감소폭, F1 손실폭 |
| 성능 영향 최소화 | 계측 적용 전후 p95 응답 지연 차이 측정·보고 |

---

<a id="team"></a>

## 팀원 소개

| 담당 | GitHub | 역할 |
|---|---|---|
| `AI-SVC` | [@r1nn-dev](https://github.com/r1nn-dev) | 플랫폼 백엔드·인프라·에이전트·관제 콘솔 |
| `AI-MDL` | [@shh5452-star](https://github.com/shh5452-star) | 탐지 모델 연구·평가 설계·실험 |

---

<a id="features"></a>

## 주요 기능

- **계측 SDK** — OTel GenAI 표준으로 모든 생성 요청에 프롬프트·모델·검색 설정 버전을 자동 기록
- **2단 검사 파이프라인** — 1단계 경량 환각 탐지 모델(ONNX Runtime, CPU) 전수 탐지 + 2단계 LLM 선별 채점으로 비용–정확도 균형점 실험
- **드리프트 감지** — 5분 창 단위 품질 시계열을 감시해 인시던트를 만들고 Slack으로 알림. 판정기는 고정 임계값·KS 검정·임베딩 거리 3가지 중 설정으로 골라 실행하고, 그중 지정한 하나의 판정으로 인시던트를 만듦
- **원인 분석 에이전트** — MCP 조회 전용 도구로 버전 이력을 탐색하고 원인 후보를 근거와 함께 제시
- **관제 콘솔** — 비용·지연 시계열, 인시던트 타임라인, 에이전트 조사 과정을 한 화면에서 확인

---

<a id="system-architecture"></a>

## 시스템 아키텍처

### 전체 스택 (로컬 Docker Compose)

수집·검사·드리프트 판정·원인 분석·주입 실험은 모두 로컬 Docker Compose 전체 스택에서 실행합니다.

```mermaid
flowchart TB
    User["사용자 / 트래픽 생성기"]
    Op["운영자 (로그인)"]
    LLM["Claude API<br/>생성(소형) · 채점·에이전트(중형)"]
    Slack["Slack Webhook"]

    subgraph Local["로컬 Docker Compose · 전체 스택"]
        RAG["RAG 서비스<br/>FastAPI · 계측 SDK(OTel GenAI)"]
        ING["Ingest API<br/>트레이스 저장 + 작업 등록"]
        EW["Eval Worker<br/>1단계 ONNX · 2단계 LLM"]
        DM["Drift Monitor<br/>5분 창 집계 · 인시던트 생성"]
        AG["원인 분석 에이전트<br/>MCP 조회 전용"]
        COL["OTel Collector"]
        DB[("PostgreSQL + pgvector")]
        PROM["Prometheus"]
        GF["Grafana"]
        CAPI["Console API"]
        CON["관제 콘솔 Next.js"]
    end

    User --> RAG --> LLM
    RAG -.-> COL --> ING --> DB
    DB --> EW --> LLM
    DB --> DM --> AG --> DB
    DM --> Slack
    DB --> CAPI --> CON
    COL --> PROM --> GF
    Op --> CON
```

> 실선: 동기, 점선: 비동기. 검사 계층은 요청 경로 밖에서 동작합니다.

### 공개 주소 (조회 전용)

공개 주소는 Vercel 프론트엔드와 조회용 백엔드 VM으로 운영합니다. VM에는 로컬 스택의 DB 사본과 Console API만 두며, 공개 주소에서는 LLM 호출과 주입 실행이 일어나지 않습니다.

```mermaid
flowchart LR
    Browser["브라우저"]
    LocalDB[("로컬 전체 스택<br/>PostgreSQL")]

    subgraph Vercel["Vercel"]
        FE["관제 콘솔 Next.js<br/>/api/* 서버 측 전달"]
    end

    subgraph VM["Azure VM · 조회용 백엔드"]
        CAPI["Console API"]
        DB[("PostgreSQL<br/>DB 사본")]
    end

    Browser --> FE --> CAPI --> DB
    LocalDB -.->|"덤프 복원"| DB
```

> 브라우저는 Vercel 주소 하나만 사용하므로 세션 쿠키가 같은 출처 안에서 오갑니다. 데이터는 덤프 시점의 사본입니다. 결정 근거는 [ADR-030](docs/adr/0030-vercel-frontend-readonly-backend-vm.md)에 있습니다.

---

<a id="results"></a>

## 실험 결과

저장소에 기록된 측정 결과입니다. 전체 지표는 각 결과 폴더의 `metrics.json`, 측정 환경은 `env.txt`에 있습니다.

| 과제 | 지표 | 값 | 결과 폴더 |
|---|---|---|---|
| 탐지 모델 효율 (INT8 양자화) | 응답 단위 F1 (RAGTruth test 2,700건) | FP32 0.761 → INT8 0.476 (−0.285, 95% CI −0.317 ~ −0.255) | [A/20261208](docs/experiments/results/A/20261208-lettucedetect-onnx-int8-s42/) |
| | 모델 크기 | 599.0 MB → 150.6 MB (0.251배) | |
| 채점 신뢰도 | MT-Bench 사람 판정 대비 일치율 · Cohen's kappa (181건) | 0.777 · 0.391 | [B/20261116](docs/experiments/results/B/20261116-judge-reliability-b1-s42/) |
| 계측 오버헤드 | p95 응답 지연 차이 (500요청 × 3시드) | 계측 OFF 66.563 ms → ON 67.863 ms (+1.3 ms), Collector 중단 시 +0.539 ms | [overhead/20261201](docs/experiments/results/overhead/20261201-sdk-overhead-s42/) |

> - 탐지 모델 효율의 F1 하락폭은 동적 양자화 설정과 측정 PC 기준입니다. 운영 1단계 탐지는 FP32 모델을 사용합니다.
> - 계측 오버헤드는 로컬 참고값(측정 PC 1대)입니다.

---

<a id="tech-stack"></a>

## 기술 스택

### Backend

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-D71F00?style=flat-square&logo=sqlalchemy&logoColor=white)
![Alembic](https://img.shields.io/badge/Alembic-6BA539?style=flat-square)
![uv](https://img.shields.io/badge/uv-DE5FE9?style=flat-square)

### AI / Model

![PyTorch](https://img.shields.io/badge/PyTorch-EE4C2C?style=flat-square&logo=pytorch&logoColor=white)
![Hugging Face](https://img.shields.io/badge/Hugging_Face-FFD21E?style=flat-square&logo=huggingface&logoColor=black)
![ONNX Runtime](https://img.shields.io/badge/ONNX_Runtime-005CED?style=flat-square&logo=onnx&logoColor=white)
![Claude API](https://img.shields.io/badge/Claude_API-D97757?style=flat-square)

### Frontend

![Next.js](https://img.shields.io/badge/Next.js_15-000000?style=flat-square&logo=nextdotjs&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?style=flat-square&logo=typescript&logoColor=white)
![Recharts](https://img.shields.io/badge/Recharts-22B5BF?style=flat-square)
![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-06B6D4?style=flat-square&logo=tailwindcss&logoColor=white)

### Database

![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![pgvector](https://img.shields.io/badge/pgvector-4169E1?style=flat-square)

### Observability

![OpenTelemetry](https://img.shields.io/badge/OpenTelemetry-F5A800?style=flat-square&logo=opentelemetry&logoColor=white)
![Prometheus](https://img.shields.io/badge/Prometheus-E6522C?style=flat-square&logo=prometheus&logoColor=white)
![Grafana](https://img.shields.io/badge/Grafana-F46800?style=flat-square&logo=grafana&logoColor=white)

### Infra · Deploy

![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat-square&logo=docker&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-2088FF?style=flat-square&logo=githubactions&logoColor=white)
![GHCR](https://img.shields.io/badge/GHCR-181717?style=flat-square&logo=github&logoColor=white)
![Vercel](https://img.shields.io/badge/Vercel-000000?style=flat-square&logo=vercel&logoColor=white)
![Azure](https://img.shields.io/badge/Azure-0078D4?style=flat-square&logo=microsoftazure&logoColor=white)

---

<a id="project-structure"></a>

## 프로젝트 구조

```text
driftsight/
├── backend/              # Python 백엔드 전체 (AI-SVC)
│   ├── alembic/          # DB 마이그레이션
│   ├── src/
│   │   ├── interfaces/   # 탐지기·판정기 인터페이스 계약 (양 파트 승인)
│   │   ├── shared/       # 공통 설정·DB 모델
│   │   ├── sdk/          # OTel 계측 SDK
│   │   ├── rag/          # 감시 대상 RAG 서비스
│   │   ├── ingest/       # 트레이스 수신·저장 API
│   │   ├── worker/       # 비동기 검사 워커
│   │   ├── drift/        # 드리프트 판정·인시던트 생성
│   │   ├── agent/        # 원인 분석 에이전트
│   │   └── console/      # 관제 콘솔 백엔드 API
│   └── tests/
├── model/                # 탐지 모델 연구 (AI-MDL)
│   ├── configs/          # 실험 설정
│   ├── src/
│   │   ├── data/         # 데이터셋 다운로드·전처리
│   │   ├── convert/      # ONNX 변환·양자화
│   │   ├── drift/        # 드리프트 판정기 3종
│   │   └── evaluate/     # 평가·오프라인 실험 스크립트
│   └── tests/
├── frontend/             # Next.js 관제 콘솔 (AI-SVC)
├── configs/              # 버전 관리 원본 (프롬프트·모델·검색 설정·주입 시나리오 등)
├── infra/                # OTel Collector·Prometheus·Grafana 설정
├── docs/                 # 설계 문서·ADR·실험 프로토콜·실험 결과
├── docker-compose.yml
├── docker-compose.override.yml   # 로컬 개발용 포트·소스 마운트
└── .env.example
```

---

<a id="developer-guide"></a>

## 개발자 안내

<details>
<summary><strong>로컬 실행</strong></summary>

Docker와 Docker Compose가 필요합니다. 전체 절차와 1단계 탐지 모델 반입·코퍼스 적재는 [Docker 운영 매뉴얼 > 3. 로컬 개발 환경 실행](docs/ops/docker.md)을 따릅니다.

### 1. 환경 변수 설정

```bash
cp .env.example .env
# .env에서 POSTGRES_PASSWORD, ANTHROPIC_API_KEY 등 필수 값을 채웁니다 (docs/ops/env-setup.md)
```

### 2. 전체 스택 기동

```bash
# docker-compose.override.yml(로컬 포트·소스 마운트)은 자동으로 함께 읽힙니다
docker compose up -d --build postgres otel-collector prometheus grafana rag ingest worker drift agent console frontend
docker compose ps
```

### 3. DB 마이그레이션·시드 계정

```bash
docker compose run --rm console alembic upgrade head
# 콘솔 로그인 계정 — .env의 CONSOLE_ADMIN_USERNAME·CONSOLE_ADMIN_PASSWORD로 생성
docker compose run --rm console python -m src.console.seed
```

### 동작 확인

| 서비스 | 주소 |
|---|---|
| 관제 콘솔 | http://localhost:3000 |
| RAG API 문서 | http://localhost:8000/docs |
| 관제 콘솔 백엔드 API 문서 | http://localhost:8002/docs |
| Grafana | http://localhost:3001 |

</details>

---

<a id="related-docs"></a>

## 관련 문서

- [문서 목록](docs/README.md)
- [Git/GitHub 메뉴얼](CONTRIBUTING.md)
- [아키텍처 결정 기록 (ADR)](docs/adr/)
- [기능 요구사항 명세](docs/specs/SDD.md)
- [API 명세](docs/specs/api.md)
- [실험 프로토콜](docs/experiments/protocol.md)
- [주입 시나리오](docs/experiments/injection-scenarios.md)
- [Docker 운영 매뉴얼 (로컬 실행·공개 주소 배포)](docs/ops/docker.md)
- [운영 런북 (배포·롤백·장애 대응)](docs/ops/runbook.md)
- [관제 콘솔 화면](docs/ui/README.md)