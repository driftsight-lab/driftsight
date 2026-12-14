# Docker 컨테이너 운영 매뉴얼

> **최종 수정일**: 2026-12-15   
> **담당**: AI-SVC

---

## 1. 컨테이너 구성

모든 Python 서비스는 `backend/`의 **단일 이미지**를 공유하며, `docker-compose.yml`에서 `command`만 달리한다.

| 서비스명 | 역할 | 내부 포트 | 외부 공개 | 로컬 포트 (override) |
| --- | --- | --- | --- | --- |
| `postgres` | PostgreSQL 16 + pgvector | 5432 | ❌ | 5433 |
| `otel-collector` | OTel Collector — OTLP HTTP 수신 | 4318 | ❌ (내부 전용, policies.md 1.5) | 4319 |
| `rag` | RAG 서비스 (FastAPI) | 8000 | ✅ | 8000 |
| `ingest` | Ingest API (FastAPI) | 8001 | ❌ | 8001 |
| `worker` | 비동기 검사 워커 | — | ❌ | — |
| `drift` | 드리프트 판정 모니터 | — | ❌ | — |
| `agent` | 원인 분석 에이전트 (내부 조사 API) | 8004 | ❌ (내부 전용, drift만 호출) | — |
| `console` | 관제 콘솔 백엔드 (FastAPI) | 8002 | ❌ | 8002 |
| `frontend` | Next.js 관제 콘솔 UI | 3000 | ✅ | 3000 |
| `prometheus` | 메트릭 수집 | 9090 | ❌ | 9091 |
| `grafana` | 대시보드 | 3000→3001 | ✅ | 3001 |
| `ds-caddy` | 조회용 VM HTTPS 프록시 (Caddy) | 80·443 | ✅ | — |
- `otel-collector` , `prometheus`
    - **로컬 포트 충돌** 대응으로 기본값에서 변경됨. `.env`에서 조정 가능.
- `ingest` , `console`
    - **`docker-compose.override.yml`** 에서만 로컬 포트 노출 (운영에서는 내부 전용).
    - `worker`·`drift`는 HTTP 포트가 없는 백그라운드 프로세스다. `agent`는 내부 네트워크에만 8004를 연다.
- `ds-caddy`
    - **조회용 VM 전용**이다. `docker-compose.yml`에 없고 4.5에서 `docker run`으로 띄워 compose 네트워크의 `console:8002`로 보낸다.

---

## 2. 메모리 할당 기준

`docker-compose.yml`에서 `mem_limit`으로 상한을 설정한다. 전체 스택을 한 호스트에서 돌릴 때 기준 RAM **8 GB**:

| 컨테이너 | mem_limit | 비고 |
| --- | --- | --- |
| `postgres` | 2048m | pgvector 인덱스 상주 고려 |
| `otel-collector` | 256m | ADR-013 명시값 |
| `rag` | 1024m | 임베딩 모델(torch) 적재 후 약 660MiB 실측(2026-12-01, 로컬) — 512m로는 한도에 붙음 |
| `ingest` | 256m |  |
| `worker` | 2048m | ONNX FP32 + 임베딩 모델 적재 후 1.3~1.5GiB 실측 — 1536m로는 한도에 붙음. INT8 전환(S-5-6) 후 재측정 |
| `drift` | 256m | APScheduler 상주 |
| `agent` | 512m | LLM 호출 버퍼 |
| `console` | 384m | 로컬 `--reload` 기준 200~245MiB 실측 |
| `frontend` | 256m | Next.js standalone |
| `prometheus` | 512m | 15일 보존 기준 |
| `grafana` | 256m |  |
| **합계** | **7,808m (7.6 GiB)** | 8 GiB 중 95% — Swap 2 GB로 스파이크 흡수. `docker compose config`의 `mem_limit` 합으로 확인 |
| `ds-caddy` | 64m | 조회용 VM 전용, 합계 제외. `docker run --memory`로 설정(4.5). 인증서 발급 직후 14MiB 실측(2026-12-14) |

---

## 3. 로컬 개발 환경 실행

### 3.1 사전 준비

```bash
# .env 파일 생성
cp .env.example .env

# 필수 값 입력 (비밀번호.md 참고)
# POSTGRES_PASSWORD, ANTHROPIC_API_KEY 등
vim .env       # macOS·Linux
notepad .env   # Windows
```

### 3.2 전체 스택 기동

`docker-compose.override.yml`은 같은 폴더에 있으면 자동으로 함께 읽힌다. 로컬 덮어쓰기는 `backend/src`만 컨테이너에 연결한다 — `backend/` 전체를 연결하면 이미지의 가상환경(`/app/.venv`)이 가려져 서비스가 뜨지 않는다.

```bash
# 이미지 빌드 + 백그라운드 실행
docker compose up -d --build postgres otel-collector prometheus grafana rag ingest worker drift agent console frontend

# 상태 확인
docker compose ps

# 전체 로그 실시간 확인
docker compose logs -f
```

> **이름 변경 전(`aisv`) 로컬 환경**: 2026-12 프로젝트 이름 통일로 compose 프로젝트·DB 사용자·DB 이름·에이전트 계정이 `driftsight`·`driftsight_ro`로 바뀌었다. `.env`의 `COMPOSE_PROJECT_NAME`·`POSTGRES_USER`·`POSTGRES_DB`·`DATABASE_URL`·`AGENT_DB_DSN`을 `.env.example`대로 고친 뒤 기동하면 새 볼륨(`driftsight_postgres_data`)으로 시작한다. 이전 데이터가 필요 없으면 `docker compose -p aisv down -v`로 옛 컨테이너·볼륨을 지운다. 이후 3.3~3.4와 코퍼스 적재(6.3)를 다시 한다.

### 3.3 DB 마이그레이션·시드 계정 (최초 실행 또는 스키마 변경 시)

```bash
# 마이그레이션 — console 환경에 AGENT_DB_DSN이 있어 driftsight_ro 비밀번호도 이때 설정된다
docker compose run --rm console alembic upgrade head

# 콘솔 시드 계정 — CONSOLE_ADMIN_USERNAME·CONSOLE_ADMIN_PASSWORD(.env)로 생성·갱신
docker compose run --rm console python -m src.console.seed
```

### 3.4 1단계 탐지 모델 반입 (최초 실행 시)

LettuceDetect 기준선은 HF에 ONNX가 없어 로컬에서 내보낸 FP32 ONNX를 쓴다(`model-registry.md` 4장 2-1). 저장소 루트 `models/lettucedetect-onnx/`(Git 제외)를 compose가 워커의 `/app/models`에 읽기 전용으로 연결한다.

```bash
ls models/lettucedetect-onnx      # model.onnx · config.json · tokenizer.json 등이 있어야 한다
docker compose restart worker     # 폴더를 새로 만든 뒤에는 워커를 다시 띄운다
```

- 기존 `.env`에 `DETECTOR_FORMAT=onnx-int8`이 남아 있으면 `onnx-fp32`로 바꾼다. 형식이 평가자 키(`evaluator_key`)에 들어가 FP32 모델 결과가 INT8로 기록된다.
- 임베딩 모델(all-MiniLM-L6-v2)은 첫 기동 때 HF에서 받아 `hf_cache` 볼륨(`/models/hf-cache`)에 둔다. RAG와 워커가 같이 쓴다.

### 3.5 서비스 접근 URL (로컬)

| 서비스 | URL | 비고 |
| --- | --- | --- |
| 관제 콘솔 (UI) | http://localhost:3000 | — |
| RAG API 문서 | http://localhost:8000/docs | — |
| Ingest API 문서 | http://localhost:8001/docs | override.yml 포트 노출 시 |
| 관제 콘솔 백엔드 | http://localhost:8002/docs | override.yml 포트 노출 시 |
| Prometheus | http://localhost:9091 | 로컬 포트 충돌로 9091 사용 |
| Grafana | http://localhost:3001 | 로컬은 익명 읽기 전용(콘솔 임베드 확인용, override). 편집은 admin / `.env`의 `GF_SECURITY_ADMIN_PASSWORD` |

---

### 3.6 SCN-001 수동 주입 시연 (테스트 계획 8.5-01~05)

계측된 요청이 1·2단 검사를 거쳐 대시보드에 도달하고, SCN-001(프롬프트 간결화) 주입 뒤 품질 시계열이 떨어지는지 로컬에서 확인한다. **실제 LLM을 호출한다** — 준비 트래픽 1,800건(0.5 rps × 60분)과 회차 생성 요청 2,700건(0.5 rps × 90분), 2단계 채점이 비용을 만든다. `LLM_BUDGET_USD`를 넘으면 2단계만 멈춘다.

**사전 준비**

| 항목 | 확인 |
| --- | --- |
| `.env` | `ANTHROPIC_API_KEY`, `RAG_INTERNAL_TOKEN`(32자 이상 무작위 — RAG·콘솔이 같은 값을 읽는다), `CONSOLE_*`, `EMBEDDING_REVISION` |
| 코퍼스 | 6.3 절차로 `corpus_chunks` 적재 |
| 질문 집합 | `model/src/data/processed/ms_marco/questions_eval_v1.jsonl`(model 파트 `prepare_msmarco` 출력) — RAG에 `/app/data/ms_marco`로 연결된다 |
| 1단계 모델 | 3.4 |
| 검사 큐 | 6.5 쿼리에서 `PENDING`·`RUNNING`이 0건 |
| baseline 창 | 판정은 정상 창 12개(1시간)가 쌓인 뒤 시작한다(policies.md 3.4). SCN-001은 주입 전 구간이 30분이라, 직전 1시간 안에 판정된 창이 없으면 아래 0) 준비 트래픽을 먼저 보낸다 |

**실행**

```bash
# 0) 준비 트래픽 60분 — 배포 설정으로 baseline 창 12개를 채운다. 끝나면 바로 회차를 시작한다
docker compose exec rag python -m src.rag.injection.warmup --minutes 60 --rps 0.5 --seed 42

# 1) 로그인 — 세션 쿠키 저장 (프론트 http://localhost:3000 경유. Secure 쿠키지만 localhost는 curl·브라우저 모두 보낸다)
curl -s -c cookie.txt -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"<CONSOLE_ADMIN_PASSWORD>"}' \
  http://localhost:3000/api/v1/auth/login

# 2) 시나리오 확인 — SCN-001 valid: true
curl -s -b cookie.txt http://localhost:3000/api/v1/injections/scenarios

# 3) 시연 회차 시작 — 30분 시점 주입(8.5-05 확인용). 바로 보고 싶으면 "immediate": true
curl -s -b cookie.txt -H 'Content-Type: application/json' \
  -H "Idempotency-Key: $(python -c 'import uuid;print(uuid.uuid4())')" \
  -d '{"scenarioId":"SCN-001","mode":"demo"}' \
  http://localhost:3000/api/v1/injections

# 4) 진행 확인 — 10초 간격 폴링 (events[].appliedAt이 채워진다)
curl -s -b cookie.txt http://localhost:3000/api/v1/injections/<runId>
```

**확인 항목**

| ID | 확인 방법 |
| --- | --- |
| 8.5-01 | 콘솔 트레이스 상세에서 버전 3종(프롬프트·모델·검색) 표시. 주입 이후 트레이스는 프롬프트가 `rag-qa-v1-terse` |
| 8.5-02 | 회차 종료 후 큐가 빌 때 `SELECT COUNT(*) FROM traces t LEFT JOIN eval_jobs j ON j.trace_pk=t.id WHERE j.status!='DONE' AND t.status='OK'` = 0 |
| 8.5-03 | 대시보드 라우팅 분포 패널에 `threshold`·`sample`·`none` 표시 |
| 8.5-04 | http://localhost:3000 로그인 → 대시보드·트레이스 화면 접근 |
| 8.5-05 | 대시보드 품질 시계열이 주입(시작 + 30분) 이후 하락, 변경 주석에 디코이(20분)·정답(30분) 두 건 |

- 과제 C·D 오프라인 평가에 쓸 회차는 3)에서 `"mode":"experiment"`로 시작한다. 실험 지표와 덤프 스크립트(`model/src/evaluate/drift_export.py`)는 `mode='experiment'`이고 `status='COMPLETED'`인 회차만 읽는다(erd.md > injection_runs). `experiment`에서는 `"immediate": true`를 함께 보낼 수 없다(api.md > 9.2).
- 회차가 끝나면 RAG가 배포 설정으로 되돌리고 그 변경도 이력에 남는다(actor `SCN-001:restore`).
- RAG를 회차 도중 재시작하면 회차는 `ABORTED`로 닫힌다. 지표에서 제외하고 다시 실행한다.
- LLM 없이 기동·1단계만 확인하려면 `WORKER_LLM_STAGE_ENABLED=false`로 워커를 띄우고 RAG 대신 수집 API로 트레이스를 넣는다(이 경우 생성·2단계 비용 없음).

---

## 4. 운영 환경 실행 (공개 주소)

공개 주소는 Vercel 프론트엔드와 조회용 백엔드 VM으로 운영한다(ADR-030). 수집·검사·드리프트·주입은 로컬 Compose(3장)에서 실행하고, VM에는 그 결과 DB 사본과 `postgres`·`console`, 앞단 프록시 `ds-caddy`만 둔다. CD는 서버에 배포하지 않으므로 아래 절차는 수동으로 한다.

```
브라우저 → Vercel(frontend, rewrite /api/*) → VM 고정 주소(Caddy 80·443) → console:8002 → postgres(DB 사본)
```

VM 공용 IP에 DNS 이름 레이블을 붙인 `<레이블>.koreacentral.cloudapp.azure.com`이 고정 주소다. VM을 재시작해도 주소가 바뀌지 않으므로 Vercel 설정은 처음 한 번만 한다.

### 4.1 VM 준비

| 항목 | 값 |
| --- | --- |
| VM | Azure, Korea Central, `Standard_B2ls_v2`(2 vCPU·4 GiB), Ubuntu 24.04 LTS x64 |
| 디스크 | OS 디스크 64 GiB — console 이미지(약 9.3 GB)와 빌드 캐시를 담는다. 30 GiB는 부족하다 |
| 공용 IP | Standard, 정적 할당. 공용 IP > 설정 > 구성 > DNS 이름 레이블에 `<레이블>`을 넣고 적용한다 |
| 인바운드 | SSH(22), HTTP(80)·HTTPS(443). 네트워크 보안 그룹 > 인바운드 보안 규칙에 TCP `80,443` 허용을 추가한다 |
| 인증 | SSH 공개 키 |

- 학생 구독은 지역별로 쓸 수 있는 크기가 제한된다. 지역을 먼저 정하고 "모든 크기 보기"의 사용 가능 그룹에서 고른다.
- 80·443은 Caddy가 인증서 발급(HTTP-01)과 HTTPS 응답에 쓴다. 이 포트로 VM 주소에 직접 접근해도 Console API는 로그인이 필요하다(policies.md > 1.5).
- 공용 IP를 삭제하면 DNS 이름 레이블도 함께 사라진다. 다시 만들면 같은 레이블을 다시 지정한다.

VM 셸에서:

```bash
# 스왑 4GB — 메모리 4GiB에서 이미지 빌드 대비
sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab

# Docker — 설치 후 다시 접속해야 docker 그룹이 적용된다
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER" && exit
```

다시 접속한 뒤:

```bash
docker compose version
git clone --branch develop https://github.com/driftsight-lab/driftsight.git ~/driftsight
```

### 4.2 `.env` 작성

조회에 필요한 값만 새로 만든다. 로컬 `.env`를 복사하지 않는다 — LLM 키·주입 토큰·Slack 웹훅이 서버에 없어야 공개 주소에서 주입이 실행되지 않는다.

```bash
cd ~/driftsight && umask 077 && cat > .env <<EOF
COMPOSE_PROJECT_NAME=driftsight
POSTGRES_PASSWORD=$(openssl rand -hex 24)
CONSOLE_SECRET_KEY=$(openssl rand -hex 32)
CONSOLE_PUBLIC_URL=<Vercel 공개 주소>
AGENT_DB_DSN=
ANTHROPIC_API_KEY=
CONSOLE_ADMIN_PASSWORD=
EMBEDDING_REVISION=
GF_SECURITY_ADMIN_PASSWORD=
EOF
```

- 빈 값 5개는 compose에 기본값이 없는 변수라 경고를 막으려고 선언만 한다. console은 쓰지 않는다.
- 관리자 계정은 4.4의 덤프에 들어 있으므로 `CONSOLE_ADMIN_PASSWORD`와 시드 실행이 필요 없다.
- 권한 확인: `stat -c %a .env` → `600`

### 4.3 console 빌드·postgres 기동

`docker-compose.override.yml` 없이 기본 파일만 쓴다. 빌드는 수 분 걸리므로 SSH가 끊겨도 계속되게 백그라운드로 돌린다.

```bash
cd ~/driftsight
nohup docker compose -f docker-compose.yml build console > ~/build.log 2>&1 &
tail -f ~/build.log                     # "Image driftsight-console Built" 확인 후 Ctrl+C
docker compose -f docker-compose.yml up -d postgres
docker compose -f docker-compose.yml ps postgres      # (healthy)
```

### 4.4 DB 사본 복원

로컬(Git Bash)에서 덤프를 만들어 VM으로 보낸다. `driftsight_ro`는 마이그레이션이 만드는 클러스터 역할이라 덤프에 들어가지 않으므로 `--no-privileges`로 GRANT를 뺀다.

```bash
# 로컬
docker exec driftsight-postgres-1 pg_dump -U driftsight -d driftsight \
  --clean --if-exists --no-owner --no-privileges | gzip > ~/driftsight.sql.gz
scp -i <SSH 키> ~/driftsight.sql.gz <VM 사용자>@<VM_IP>:~/
```

```bash
# VM
cd ~/driftsight
gunzip -c ~/driftsight.sql.gz | docker compose -f docker-compose.yml exec -T postgres \
  psql -U driftsight -d driftsight -q > ~/restore.log 2>&1
echo "exit $? / ERROR $(grep -c ERROR ~/restore.log)"     # exit 0 / ERROR 0
```

- 로컬과 VM에서 `traces`·`evaluations`·`users` 등 행 수를 같은 쿼리로 세어 비교한다. 로컬 drift가 돌고 있으면 `quality_windows`는 덤프 뒤에 늘어난 만큼 차이 난다.

### 4.5 console 기동·외부 공개 (Caddy)

4.1의 DNS 이름 레이블과 인바운드 80·443을 먼저 마친다. Caddy는 시작하자마자 80번으로 인증서를 받으므로, 주소가 VM IP로 풀리지 않거나 80번이 닫혀 있으면 첫 발급이 실패한다.

```bash
nslookup <레이블>.koreacentral.cloudapp.azure.com      # 로컬에서 — VM 공용 IP가 나와야 한다
sudo ufw status                                        # VM에서 — inactive (active면 sudo ufw allow 80,443/tcp)
```

```bash
cd ~/driftsight
docker compose -f docker-compose.yml up -d console
docker run --rm --network driftsight_default curlimages/curl -s -o /dev/null \
  -w '%{http_code}\n' http://console:8002/api/v1/auth/me          # 401

# Caddy — compose 네트워크에 붙여 console:8002로 보낸다. 설정 파일 없이 인증서 발급·HTTPS 리다이렉트를 켠다
docker run -d --name ds-caddy --restart unless-stopped --network driftsight_default \
  -p 80:80 -p 443:443 --memory 64m --memory-swap 64m \
  -v caddy_data:/data -v caddy_config:/config \
  caddy:2 caddy reverse-proxy --from <레이블>.koreacentral.cloudapp.azure.com --to console:8002
docker logs ds-caddy 2>&1 | grep -iE 'certificate obtained|error' | tail -5   # certificate obtained successfully
```

- 네트워크 이름은 `COMPOSE_PROJECT_NAME` 기준(`driftsight` → `driftsight_default`)이다.
- 인증서는 볼륨 `caddy_data`에 저장되어 컨테이너를 다시 만들어도 재발급하지 않는다. 만료 전 갱신은 Caddy가 자동으로 한다.
- 첫 기동 로그의 `"error": "open /data/caddy/acme/.../default.json: no such file or directory"`는 `level: info`이며 ACME 계정을 새로 만든다는 뜻이다.
- 발급이 실패하면 컨테이너를 지웠다 만들기를 반복하지 않는다. Caddy가 스스로 재시도하며, 반복 생성은 발급 한도를 쓴다(runbook.md > 3.8).

### 4.6 Vercel 설정

| 항목 | 값 |
| --- | --- |
| Import | GitHub 저장소에서 frontend 하나만(single project) |
| Root Directory | `frontend` (Preset Next.js) |
| Environment Variables | `CONSOLE_API_URL` = `https://<레이블>.koreacentral.cloudapp.azure.com`(끝 `/` 없이), **Production만** |

- `NEXT_PUBLIC_API_URL`은 넣지 않는다. 브라우저가 백엔드에 직접 요청하게 되어 세션 쿠키가 전달되지 않는다(env-setup.md > Frontend).
- `CONSOLE_API_URL`은 빌드 시 평가된다. 값을 바꾸면 Deployments > 최신 Production 배포 > **Redeploy**를 한다.
- Secret 유형으로 저장한 값은 다시 볼 수 없다. 바꿀 때는 Edit에서 새로 입력한다.

### 4.7 확인

```bash
# 로컬에서
curl -s -o /dev/null -w '%{http_code}\n' https://<레이블>.koreacentral.cloudapp.azure.com/api/v1/auth/me    # 401
curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' http://<레이블>.koreacentral.cloudapp.azure.com/api/v1/auth/me
                                                                                       # 308 https://…/api/v1/auth/me
curl -s -o /dev/null -w '%{http_code}\n' <Vercel 공개 주소>/api/v1/auth/me                                   # 401
```

- 브라우저 시크릿 창에서 공개 주소 → 콘솔 로그인 → 대시보드·트레이스에 DB 사본 데이터가 보이는지 확인한다.
- VM 재부팅 후에도 `postgres`·`console`·`ds-caddy`가 다시 올라오고 주소가 그대로여야 한다. `sudo reboot` 1~2분 뒤 `docker ps`와 위 401로 확인한다. Vercel 설정은 바꾸지 않는다.
- 로그인 잠금은 아이디 + 클라이언트 IP 기준인데, 프록시(Caddy) 뒤에서는 모든 사용자가 Caddy 컨테이너 IP로 보인다. 같은 아이디를 여러 사람이 쓰면 잠금을 함께 받는다(policies.md > 1.1).

---

## 5. 이미지 빌드

### 5.1 로컬 빌드

```bash
# backend 이미지만 재빌드
docker compose build backend

# 특정 서비스만 재빌드 후 재시작
docker compose up -d --build worker
```

### 5.2 GHCR 푸시 (cd.yml에서 자동 처리)

```bash
# GitHub Container Registry 로그인
echo "${GHCR_TOKEN}" | docker login ghcr.io -u <GITHUB_USERNAME> --password-stdin

# 이미지 빌드 & 태그 & 푸시 (SHA 태그 방식, ADR-019)
IMAGE_TAG=sha-$(git rev-parse --short HEAD)

docker build -t ghcr.io/driftsight-lab/driftsight/backend:${IMAGE_TAG} ./backend
docker push ghcr.io/driftsight-lab/driftsight/backend:${IMAGE_TAG}

docker build -t ghcr.io/driftsight-lab/driftsight/frontend:${IMAGE_TAG} ./frontend
docker push ghcr.io/driftsight-lab/driftsight/frontend:${IMAGE_TAG}
```

---

## 6. 로그 및 디버깅

### 6.1 서비스별 로그

```bash
# 특정 서비스 로그 실시간 확인
docker compose logs -f rag
docker compose logs -f worker
docker compose logs -f ingest
docker compose logs -f drift
docker compose logs -f agent
docker compose logs -f console
docker compose logs -f postgres
docker compose logs -f otel-collector

# 마지막 100줄 확인
docker compose logs --tail=100 worker
```

### 6.2 컨테이너 쉘 진입

```bash
# Python 서비스 쉘
docker compose exec worker bash

# PostgreSQL 콘솔
docker compose exec postgres psql -U driftsight driftsight

```

### 6.3 RAG 코퍼스 적재

코퍼스(`model` 파트 `prepare_msmarco` 출력 `corpus.jsonl`)를 현재 검색 설정 버전으로 `corpus_chunks`에 적재한다. 같은 버전 재적재는 중복이 생기지 않는다.

```bash
docker compose run --rm   -v "$(pwd)/model/src/data/processed/ms_marco/corpus.jsonl:/app/data/corpus.jsonl:ro"   -e RAG_CORPUS_PATH=/app/data/corpus.jsonl   rag python -m src.rag.index_corpus
```

### 6.4 OTel 스팬 수신 확인

```bash
# Collector가 스팬을 받고 있는지 확인
docker compose logs -f otel-collector

# Ingest API 수신 확인
docker compose logs -f ingest | grep "trace"
```

### 6.5 Worker 검사 작업 대기열 확인

```bash
docker compose exec postgres psql -U driftsight driftsight -c "
  SELECT status, COUNT(*)
  FROM eval_jobs
  GROUP BY status
  ORDER BY status;
"
```

### 6.6 메모리 사용량 확인

```bash
# 전체 컨테이너 실시간 리소스
docker stats

# 특정 컨테이너 상세 (worker mem_limit 초과 여부)
docker stats driftsight-worker-1 --no-stream

# Swap 사용량 (서버에서)
free -h
```

---

## 7. 데이터 초기화

> **주의:** 아래 명령은 볼륨을 삭제한다. 복구 불가.
> 

```bash
# 컨테이너만 종료 (데이터 유지)
docker compose down

# 컨테이너 + 볼륨 삭제 (DB 데이터 포함)
docker compose down --volumes

# 특정 볼륨만 삭제 (DB만 초기화)
docker compose down
docker volume rm driftsight_postgres_data
docker compose up -d
docker compose exec console alembic upgrade head
```

### 7.1 DB 백업 및 복원

```bash
# 백업 (서버에서 실행)
docker compose exec postgres pg_dump -U driftsight driftsight > backup_$(date +%Y%m%d_%H%M%S).sql

# 복원
docker compose exec -T postgres psql -U driftsight driftsight < backup_20261102_120000.sql
```

---

## 8. 자주 쓰는 명령어

```bash
# 서비스 상태 한 눈에 확인
docker compose ps

# 특정 서비스만 재시작
docker compose restart worker

# worker만 2개로 스케일 아웃 (실험용)
docker compose up -d --scale worker=2

# 전체 Docker 사용 디스크
docker system df

# 미사용 리소스 정리 (볼륨 제외)
docker system prune -f

# 이미지만 정리 (전체)
docker image prune -a -f

# 컨테이너 IP 확인
docker inspect -f '{{.Name}} - {{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' \
  $(docker compose ps -q)
```

---

## 메모

- `docker-compose.yml` 변경 시 반드시 AI-SVC 승인 후 PR 병합 (CODEOWNERS 규칙)
- 로컬 포트 충돌 시 `.env`에서 `POSTGRES_HOST_PORT` 값 변경

---

end.