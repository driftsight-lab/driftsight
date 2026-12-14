# RunBook 메뉴얼

> **최종 수정일**: 2026-12-15 
> **담당**: AI-SVC

---

## 목적
이 문서는 배포·롤백·장애 대응 절차를 기술한다. 실제 상황에서는 순서를 바꾸지 말고 이 절차를 따른다.

---

## 1. 일반 배포

공개 주소는 Vercel 프론트엔드와 조회용 백엔드 VM(`postgres`·`console`, DB 사본)으로 운영한다(ADR-030). CD(`cd.yml`)는 GHCR 이미지 빌드·푸시만 하고 서버에 배포하지 않으므로 VM은 수동으로 배포한다.

### 1.1 처음 배포

`docs/ops/docker.md` > 4(4.1 VM 준비 ~ 4.7 확인)를 순서대로 실행한다. Vercel 설정은 4.6이다.

### 1.2 코드 변경 반영 (조회용 VM)

```bash
ssh -i <SSH 키> <VM 사용자>@<VM_IP>
cd ~/driftsight

git pull origin develop
docker compose -f docker-compose.yml build console
docker compose -f docker-compose.yml up -d console

# 배포 확인
docker compose -f docker-compose.yml ps
docker compose -f docker-compose.yml logs --tail=50 console
```

- VM에서는 마이그레이션을 실행하지 않는다. 스키마는 로컬에서 마이그레이션한 DB 덤프에 들어 있다.
- DB 사본 갱신은 `docker.md` > 4.4를 다시 실행한다.
- Vercel `CONSOLE_API_URL`을 바꾸면 Redeploy한다(`docker.md` > 4.6).

### 1.3 배포 후 확인 체크리스트

- [ ]  `docker compose -f docker-compose.yml ps` — `postgres` `(healthy)`, `console` `Up`
- [ ]  `docker ps --filter name=ds-caddy` — `ds-caddy` `Up` (compose 밖 컨테이너라 위 명령에 나오지 않는다)
- [ ]  `curl -s -o /dev/null -w '%{http_code}\n' <Vercel 공개 주소>/api/v1/auth/me` — `401`
- [ ]  브라우저 시크릿 창 — 공개 주소 로그인 후 대시보드·트레이스 로딩 확인(`docker.md` > 4.7)

---

## 2. 롤백

### 2.1 이전 버전으로 롤백 (조회용 VM)

VM은 GHCR 이미지를 받지 않고 직접 빌드하므로, 이전 커밋으로 되돌려 다시 빌드한다.

```bash
cd ~/driftsight
git log --oneline -5                    # 되돌릴 커밋 확인
git checkout <이전 커밋>
docker compose -f docker-compose.yml build console
docker compose -f docker-compose.yml up -d console

# 확인
docker compose -f docker-compose.yml ps
```

- 다시 최신으로 돌아갈 때는 `git checkout develop` 후 같은 빌드·기동 명령을 실행한다.
- 공개 주소가 백엔드에 닿지 않으면 Vercel `CONSOLE_API_URL`을 이전 값으로 되돌리고 Redeploy한다(`docker.md` > 4.6).

### 2.2 Git revert 후 재배포

```bash
# 로컬에서 문제 커밋을 revert (공유 브랜치는 reset 금지 — CONTRIBUTING.md §8.5)
git revert <commit-hash>
git push origin main

# → revert가 반영되면 VM에서 1.2 절차로 다시 빌드한다 (CD는 이미지 빌드만, ADR-030)
```

### 2.3 DB 스키마 롤백 (Alembic)

```bash
# 현재 revision 확인
docker compose exec console alembic current

# 전체 이력 확인
docker compose exec console alembic history

# 마지막 1단계 되돌리기
docker compose exec console alembic downgrade -1

# 특정 revision으로 되돌리기
docker compose exec console alembic downgrade <revision>
```

> ⚠️ 스키마 롤백은 데이터 손실이 발생할 수 있다. 반드시 DB 백업 후 진행한다.
> 

---

## 3. 장애 대응

> 3.1~3.7은 로컬 Docker Compose 전체 스택 기준이다. 공개 주소 VM에는 `postgres`·`console`·`ds-caddy`만 있으며, 공개 주소 장애는 3.8을 따른다.

### 3.1 서비스 전체 다운 (컨테이너 재시작)

```bash
# 모든 컨테이너 재시작
docker compose restart

# 특정 서비스만
docker compose restart worker
docker compose restart ingest
```

**원인 조사:**

```bash
docker compose logs --tail=200 <서비스명>
docker inspect $(docker compose ps -q <서비스명>)
```

### 3.2 DB 연결 불가

**증상:** `asyncpg.exceptions.ConnectionDoesNotExistError` 또는 연결 타임아웃

```bash
# PostgreSQL 컨테이너 상태 확인
docker compose ps postgres
docker compose logs postgres

# 재시작
docker compose restart postgres

# 연결 직접 테스트
docker compose exec postgres psql -U driftsight driftsight -c "\l"
```

**커넥션 풀 고갈 시:**

```bash
docker compose exec postgres psql -U driftsight driftsight -c "
  SELECT count(*), state
  FROM pg_stat_activity
  WHERE datname = 'driftsight'
  GROUP BY state;
"

# 유휴 연결 강제 종료
docker compose exec postgres psql -U driftsight driftsight -c "
  SELECT pg_terminate_backend(pid)
  FROM pg_stat_activity
  WHERE state = 'idle'
    AND datname = 'driftsight'
    AND pid <> pg_backend_pid();
"
```

### 3.3 OOM (Out of Memory) 컨테이너 종료

**증상:** `docker compose ps`에서 컨테이너 상태 `Exit 137`

```bash
# 원인 확인
docker inspect <container_id> | grep -A5 OOMKilled

# 메모리 사용량 확인
docker stats --no-stream

# Swap 상태 확인
free -h
swapon --show
```

**대응:**

1. `docker-compose.yml`에서 해당 서비스의 `mem_limit` 상향 조정
2. Swap 공간 확장 (`docker.md` > 4.1 참고)
3. worker의 경우 `WORKER_BATCH_SIZE`·`WORKER_CONCURRENCY` 축소 (`.env`)

### 3.4 Worker 검사 작업 적체

**증상:** Grafana에서 `PENDING` 작업이 계속 누적

```bash
# 적체 상태 확인 (eval_jobs는 PostgreSQL SKIP LOCKED 기반 큐, ADR-004)
docker compose exec postgres psql -U driftsight driftsight -c "
  SELECT status, COUNT(*), MIN(created_at), MAX(created_at)
  FROM eval_jobs
  GROUP BY status
  ORDER BY status;
"

# Worker 로그 확인
docker compose logs -f worker

# Worker 재시작
docker compose restart worker
```

**stale lock 수동 회수 (자동 회수가 안 될 때):**

```bash
# 5분 이상 RUNNING 상태인 작업 확인 (policies.md §2.1: stale lock TTL 5분)
docker compose exec postgres psql -U driftsight driftsight -c "
  SELECT id, trace_pk, locked_at, locked_by, attempts
  FROM eval_jobs
  WHERE status = 'RUNNING'
    AND locked_at < NOW() - INTERVAL '5 minutes';
"

# 수동으로 PENDING 복귀
docker compose exec postgres psql -U driftsight driftsight -c "
  UPDATE eval_jobs
  SET status = 'PENDING',
      locked_at = NULL,
      locked_by = NULL,
      available_at = NOW(),
      attempts = attempts + 1
  WHERE status = 'RUNNING'
    AND locked_at < NOW() - INTERVAL '5 minutes';
"
```

**FAILED 작업 강제 재처리:**

```bash
docker compose exec postgres psql -U driftsight driftsight -c "
  UPDATE eval_jobs
  SET status = 'PENDING',
      attempts = 0,
      available_at = NOW(),
      last_error = NULL
  WHERE status = 'FAILED';
"
```

### 3.5 디스크 공간 부족

```bash
# 확인
df -h
docker system df

# 안전 정리 (실행 중 이미지는 보호됨)
docker image prune -f
docker builder prune -f

# 로그 파일 정리
find /var/lib/docker/containers -name "*.log" -exec truncate -s 0 {} \;
```

### 3.6 ONNX 모델 로드 실패

```bash
# Worker 로그 확인
docker compose logs worker | grep -i "error\|onnx\|model"

# 모델 파일 존재 여부 확인
docker compose exec worker ls -lh /app/models

# SP2: LettuceDetect 기준선 모델 재다운로드 (ADR-027)
docker compose exec worker python -c "
from huggingface_hub import snapshot_download
snapshot_download(
    repo_id='KRLabsOrg/lettucedect-base-modernbert-en-v1',
    local_dir='/app/models',
    force_download=True
)
print('완료')
"

docker compose restart worker
```

### 3.7 OTel 스팬 수신 중단

**증상:** Grafana에서 스팬 수신량 0, 또는 ingest에 새 traces가 쌓이지 않음

```bash
# Collector 상태 확인
docker compose logs otel-collector | grep -E "Everything is ready|error"

# Collector가 Ingest API로 전송 중인지 확인
docker compose logs otel-collector | grep "otlphttp/ingest"

# Ingest API 수신 확인
docker compose logs ingest | tail -30

# 최근 1분간 수집된 traces 수 확인
docker compose exec postgres psql -U driftsight driftsight -c "
  SELECT COUNT(*) FROM traces
  WHERE created_at > NOW() - INTERVAL '1 minute';
"
```

### 3.8 공개 주소 장애 (조회용 VM)

**증상:** 공개 주소 `/api/v1/auth/me`가 `401`이 아님(`5xx`·연결 실패), 브라우저 로그인 실패, 또는 인증서 오류

```bash
# 로컬에서 — 어느 구간이 끊겼는지 확인
curl -s -o /dev/null -w '%{http_code}\n' <Vercel 공개 주소>/api/v1/auth/me                               # 401
curl -s -o /dev/null -w '%{http_code}\n' https://<레이블>.koreacentral.cloudapp.azure.com/api/v1/auth/me  # 401

# VM에서
docker ps --format '{{.Names}}\t{{.Status}}'                       # postgres·console·ds-caddy Up
docker logs --since 10m ds-caddy 2>&1 | grep -iE 'error|obtain' | tail -5
```

**대응:**

1. **고정 주소 직접 확인은 `401`, 공개 주소만 실패:** Vercel `CONSOLE_API_URL` 값과 마지막 배포를 확인하고 Redeploy한다(`docker.md` > 4.6).
2. **고정 주소에 연결되지 않음:** 포털에서 VM이 실행 중인지 확인하고, 정지돼 있으면 시작한다. 크레딧이 소진돼 구독이 비활성이면 VM을 시작할 수 없다 — 로컬 Docker로 console을 띄우고 Cloudflare Quick Tunnel 주소를 `CONSOLE_API_URL`에 넣어 Redeploy한다.
3. **인증서 오류·발급 실패:** `docker logs ds-caddy`에서 원인을 본다. 흔한 원인은 80번 미개방(NSG 인바운드), DNS 이름 레이블이 VM IP로 풀리지 않음, 발급 한도다. 원인을 고친 뒤 `docker restart ds-caddy` 한 번으로 재시도한다. 컨테이너를 지웠다 만들기를 반복하지 않는다(`docker.md` > 4.5).
4. **컨테이너가 멈춤:** `docker start ds-caddy` 또는 `docker compose -f docker-compose.yml up -d console`. 재부팅 후 자동 기동은 `docker.md` > 4.7에서 확인한다.
5. **백엔드를 다른 곳으로 옮겼다가 되돌릴 때:** `CONSOLE_API_URL`을 이전 주소로 바꾸고 Redeploy한다(2.1).

---

## 4. 서비스별 점검 항목

> 로컬 Docker Compose 전체 스택 기준이다. 공개 주소 VM에는 `postgres`·`console`·`ds-caddy`만 있다.

### 4.1 RAG 서비스

```bash
# Health check
curl http://localhost:8000/health

# 최근 traces 수신 확인
docker compose exec postgres psql -U driftsight driftsight -c "
  SELECT COUNT(*), MAX(started_at)
  FROM traces
  WHERE started_at > NOW() - INTERVAL '5 minutes';
"
```

### 4.2 Worker 정상 동작 확인

```bash
# 작업 처리 로그 (최근)
docker compose logs worker | grep -E "processing|completed|error" | tail -20

# 처리 통계 (최근 1시간)
docker compose exec postgres psql -U driftsight driftsight -c "
  SELECT status, COUNT(*), AVG(EXTRACT(EPOCH FROM (updated_at - created_at))) AS avg_sec
  FROM eval_jobs
  WHERE created_at > NOW() - INTERVAL '1 hour'
  GROUP BY status;
"

# 2단 구조 라우팅 분포 확인
docker compose exec postgres psql -U driftsight driftsight -c "
  SELECT routed_reason, stage, COUNT(*)
  FROM evaluations
  WHERE created_at > NOW() - INTERVAL '1 hour'
  GROUP BY routed_reason, stage
  ORDER BY stage, routed_reason;
"
```

### 4.3 OTel 파이프라인 점검

```bash
# Collector 수신 및 전송 확인
docker compose logs otel-collector | grep -E "received|exported|error" | tail -20

# traces·spans 저장 확인
docker compose exec postgres psql -U driftsight driftsight -c "
  SELECT
    (SELECT COUNT(*) FROM traces WHERE created_at > NOW() - INTERVAL '5 minutes') AS traces_5m,
    (SELECT COUNT(*) FROM spans  WHERE created_at > NOW() - INTERVAL '5 minutes') AS spans_5m;
"
```

### 4.4 Drift Monitor 점검

```bash
# 최근 quality_windows 집계 확인
docker compose exec postgres psql -U driftsight driftsight -c "
  SELECT metric, window_start, mean_score, is_drift, detector_name
  FROM quality_windows
  ORDER BY window_start DESC
  LIMIT 10;
"

# 미해결 인시던트 확인
docker compose exec postgres psql -U driftsight driftsight -c "
  SELECT id, metric, detected_at, status
  FROM incidents
  WHERE status IN ('OPEN', 'INVESTIGATING')
  ORDER BY detected_at DESC;
"
```

---

## 5. 긴급 알림 채널

| 상황 | 알림 경로 |
| --- | --- |
| 드리프트 감지 (자동) | Drift Monitor → Slack `#quality` (ADR-011) |
| 운영 이상 감지 (자동) | Drift Monitor → Slack `#ops` (ADR-011) |
| 수동 이상 발견 | 팀 Slack `#incident` 채널에 직접 공유 |

**인시던트 보고 양식 (Slack에 붙여 넣기):**

```
🚨 인시던트 보고
- 발생 시각:
- 증상:
- 영향 범위:
- 현재 상태: [조사 중 / 대응 중 / 해결됨]
- 조치 내용:
- 재발 방지:
```

---

## 6. 조회용 VM 정리

채점이 끝나면 공개 주소의 조회용 백엔드 VM을 정리한다(ADR-030).

**삭제 전 필수 체크리스트:**

- [ ]  DB 백업 완료

```bash
# VM에서 실행
cd ~/driftsight
docker compose -f docker-compose.yml exec -T postgres pg_dump -U driftsight driftsight | gzip > ~/backup_$(date +%Y%m%d).sql.gz

# 로컬로 복사 (로컬 Git Bash에서 실행)
scp -i <SSH 키> <VM 사용자>@<VM_IP>:~/backup_*.sql.gz ./
```

- [ ]  백업 파일 로컬 보관 확인

**다시 만들 때:**

→ `docs/ops/docker.md` > 4를 순서대로 실행한다.

---

## 메모

- 이 런북은 실제 장애 대응 중에도 읽을 수 있도록 간결하게 유지한다.
- 절차가 변경되면 반드시 이 문서를 함께 업데이트한다.
- `docker-compose.yml` 변경 시 CODEOWNERS 규칙에 따라 AI-SVC 승인 필수.

---

end.