# 타르코프 도서관 · AIOps

타르코프 도서관의 **서비스 로그와 시스템 지표를 수집하고, Codex로 운영 보고서를 만드는 프로젝트**입니다. 일일 점검에 장애·성능 분석을 함께 담고, 일일 결과를 모아 주간·월간 보고서를 생성합니다.

Airflow가 정해진 시간에 HTTP API를 호출하고, 운영자는 조회 전용 웹에서 보고서와 수집·작업 상태를 확인합니다. 원본 로그나 서비스 설정을 변경하지 않으며, 분석 결과에 따른 자동 복구·배포는 수행하지 않습니다.

## 전체 서비스에서 맡은 역할

Airflow는 게임 데이터 갱신과 정기 작업을, FastAPI·Next.js는 사용자 기능과 화면을 담당합니다. 이 프로젝트는 각 서비스가 남긴 기록을 읽고 운영 상태를 분석합니다.

```mermaid
flowchart LR
    Services[서비스 로그 · 시스템 지표] -->|증분 수집| Collector[AIOps Collector]
    Airflow[Airflow] -->|HTTP 요청| API[AIOps API]
    API --> Collector
    Collector --> Files[(수집 배치 · 체크포인트)]
    Files -->|기간별 입력| Worker[단일 Worker]
    API -->|작업 접수 · Worker 실행| Worker
    Worker --> Codex[Codex CLI]
    Codex -->|분석 결과| Worker
    Worker --> DB[(PostgreSQL 보고서 · 작업 이력)]
    DB -->|조회| API
    Web[조회 전용 웹] -->|GET 요청| API
    Operator[운영자] --> Web
```

AIOps는 로그와 Codex 인증을 사용할 수 있는 호스트에서 실행합니다. Docker의 Airflow는 API로 요청하므로 프로젝트·원본 로그·인증 파일을 컨테이너에 공유할 필요가 없습니다. DAG와 스케줄은 별도 Airflow 프로젝트에서 관리합니다.

## 제공하는 기능

| 영역          | 하는 일                                                                | 주요 코드                                     |
| ------------- | ---------------------------------------------------------------------- | --------------------------------------------- |
| 로그 수집     | 파일의 새로 추가된 부분 읽기, 회전·중단 복구, 서비스별 수집 한도 배분  | `src/aiops/collectors/files.py`, `store.py`   |
| 정규화·마스킹 | 시각·수준·서비스 정규화, 다중행 결합, 민감정보 마스킹, 오류·HTTP 집계  | `src/aiops/collectors/parse.py`, `redact.py`  |
| 시스템 지표   | CPU·메모리·디스크와 선택한 Docker 컨테이너 상태·자원 조회              | `src/aiops/collectors/system.py`, `docker.py` |
| 정기 보고서   | 한국 시간 기준 기간 입력, 누락 표시, 수정본·하위 보고서 의존 관계 관리 | `src/aiops/reporting/`                        |
| AI 분석       | 기존 Codex 로그인 재사용, 구조화된 결과와 근거 검증                    | `src/aiops/providers/`                        |
| 작업 처리     | PostgreSQL 작업 큐, 단일 Worker 잠금, 실패 분류와 재시도               | `src/aiops/worker.py`, `storage/`             |
| HTTP API      | 수집·보고서 접수·Worker 실행, 공개 진행 메시지 SSE 전송                | `src/aiops/api.py`, `streaming.py`            |
| 조회 웹       | 보고서 목록·상세, 수집 범위, 작업 상태와 최근 추이                     | `src/aiops/web/`, `web_server.py`             |

## 실행 환경과 설정

macOS 또는 Linux에서 Python 3.12 이상과 `uv`를 사용합니다. 파일 잠금과 POSIX 프로세스 그룹을 사용합니다. Codex를 실행할 계정으로 CLI 설치와 로그인을 먼저 확인합니다.

```sh
npm install -g @openai/codex@latest
codex login --device-auth
codex login status
uv sync --locked
```

명령은 프로젝트 루트에서 실행합니다. `uv run`은 프로젝트 가상환경을 사용하므로 별도 활성화가 필요하지 않습니다.

실행 환경에 필요한 연결 및 인증 설정은 별도로 관리합니다. 인증과 실행 방식은 [Provider 안내](docs/CODEX_PROVIDER.md)를 참고하세요.

## 상세 문서

| 문서                                                                              | 내용                                 |
| --------------------------------------------------------------------------------- | ------------------------------------ |
| [수집 안내](docs/COLLECTION.md)                                                   | 증분 읽기·회전·한도·체크포인트·보관  |
| [정기 보고서](docs/REPORTING.md)                                                  | 기간·근거·수정본·누락·장애·성능 분석 |
| [PostgreSQL·Worker](docs/POSTGRES_WORKER.md)                                      | DB 준비·마이그레이션·큐·재시도·복구  |
| [Airflow API](docs/AIRFLOW_API.md)                                                | 외부 호출 계약과 작업 상태           |
| [Worker 스트리밍](docs/WORKER_STREAM.md)                                          | SSE 이벤트와 Airflow 로그 수신       |
| [일일 심화 조사](docs/INVESTIGATION.md) | 현재 상태 조회·원인 확인·대응 가이드·일일 DAG 연결 |
| [조회 웹](docs/WEB.md)                                                            | 화면·조회 API·접근 방식              |
| [Codex Provider](docs/CODEX_PROVIDER.md)                                          | 실행·인증·모델·진행 이벤트           |
| [보안](docs/SECURITY.md) · [배치 계약](docs/BATCH_CONTRACT.md)                    | 읽기 경계·마스킹·입출력 기준         |

[개발 기록 · Velog](https://velog.io/@poeynus)
