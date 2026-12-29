# NANA — 업무 비서 설계 문서 (Daily Briefing)

> 이 문서는 NANA의 **설계 문서**입니다. 이번 단계에서는 문서와 설정 예시만 작성했으며,
> 실제 계정 연동(Gmail, Google Calendar), 프로그램 설치 및 실행은 하지 않았습니다.

- 문서 기준일: 2026-12-16
- 기준 시간대: Asia/Seoul
- 기존 README: 이 폴더에 기존 NANA README가 없어 새로 작성함. 이후 수정 시 기존 내용을 임의로 삭제하지 않음.

---

## 0. 구현 현황

| 구분 | 항목 | 상태 |
|---|---|---|
| 문서 | 기능 설계 (이 README) | ✅ 작성 완료 |
| 설정 | `config/briefing.yaml` 예시 | ✅ 작성 완료 |
| 폴더 | 업무 분야별 폴더 6개 | ✅ 생성 완료 (빈 폴더) |
| 1 | 업무 기억 (Work Memory) | ⏳ 향후 구현 |
| 2 | 메일 중복 방지 (Email Deduplication) | ⏳ 향후 구현 |
| 3 | 업무 인수인계 (Daily Handover) | ⏳ 향후 구현 |
| 4 | 작업 검증 (Work Validation) | ⏳ 향후 구현 |
| 5 | 정기 브리핑 (Daily Briefing) | ⏳ 향후 구현 |
| 연동 | Gmail / Google Calendar API | ⏳ 향후 구현 (계정 연동 안 함) |
| 실행 | Windows 작업 스케줄러 등록 | ⏳ 향후 구현 (등록 안 함) |

> 표시 규칙: ✅ 실제로 만들어진 것, ⏳ 설계만 되어 있고 아직 동작하지 않는 것.

---

## 1. 폴더 구조

```
Ai-Agent/workspace/01_Daily_Briefing/
├── README.md                      ← 이 문서
├── config/
│   └── briefing.yaml              ← 정기 브리핑 설정 예시
├── skill/                         ← (빈 폴더)
├── 01_Electrical_PLC_Summary/     ← 전기 PLC 업무 요약
├── 02_SCADA_Summary/              ← SCADA 업무 요약
├── 03_Email_Analysis_Summary/     ← 이메일 분석 요약
├── 04_Email_Reply/                ← 이메일 답장 초안
├── 05_Today_Schedule_Briefing/    ← 오늘의 일정 브리핑
├── 06_AutoCAD_Summary/            ← AutoCAD 업무 요약
│
│   (아래는 향후 구현 시 생성 — 현재 없음)
├── data/nana.db                   ← SQLite 데이터베이스
├── memory/projects/               ← 프로젝트별 요약 Markdown
└── reports/daily/                 ← 브리핑 및 인수인계 문서
```

- 비밀 정보(API 키, OAuth 토큰 등)는 이 폴더에 두지 않고 `Ai-Agent/config/`(환경변수)에서 관리한다.
- 아래 문서에 나오는 경로는 모두 `Ai-Agent/workspace/01_Daily_Briefing/` 기준 상대 경로이다.

---

## 2. 공통 설계

### 2.1 공통 업무 테이블 `tasks`

메일, 브리핑, 인수인계, 업무 기억이 모두 이 테이블을 함께 사용한다. 업무 ID(`task_id`)는 한 번 만들어지면 바뀌지 않는다.

| 컬럼 | 타입 | 설명 |
|---|---|---|
| task_id | TEXT PK | 업무 고유 ID (예: `T-20261216-001`) |
| project_id | TEXT FK | 관련 프로젝트 (`projects.project_id`), 없으면 NULL |
| domain | TEXT | `plc` / `scada` / `autocad` / `email` / `schedule` / `general` |
| title | TEXT | 업무 제목 |
| source_type | TEXT | `email` / `calendar` / `user` / `handover` |
| source_ref | TEXT | 출처 식별자 (예: Gmail Message ID) |
| status | TEXT | `todo` / `in_progress` / `on_hold` / `done` / `delayed` |
| priority | INTEGER | 1(최상) ~ 5(최하) |
| progress | INTEGER | 진행률 0 ~ 100 |
| due_date | TEXT | 마감일 (ISO 8601) |
| carried_over_count | INTEGER | 다음 근무일로 넘어간 횟수 |
| created_at / updated_at | TEXT | 생성·수정 시각 (Asia/Seoul, ISO 8601) |

- 같은 출처로 업무가 두 번 만들어지지 않도록 `UNIQUE(source_type, source_ref)`를 건다.
- 상태가 바뀔 때마다 `task_history(task_id, field, old_value, new_value, changed_at, changed_by)`에 기록한다.

### 2.2 공통 원칙

- 확인할 수 없는 정보는 추측하지 않고 **확인 불가**로 표시한다.
- 모든 시각은 Asia/Seoul 기준 ISO 8601 형식으로 저장한다.
- 외부로 나가는 동작(메일 발송, PLC 다운로드, 원본 파일 덮어쓰기)은 반드시 사용자 승인을 받은 뒤 실행한다.

### 2.3 사용자 승인이 필요한 동작 (전체 기능 공통)

| 동작 | 승인 필요 | 비고 |
|---|---|---|
| 메일 회신 발송 | 필수 | NANA는 초안 작성까지만 하고 `승인 대기` 상태로 둔다 |
| PLC 프로그램 다운로드 및 설비 운전 | 필수 | NANA는 직접 실행하지 않는다 |
| 기존 기억과 충돌하는 정보 반영 | 필수 | 변경 전후를 비교해서 보여준다 |
| 기억 삭제 | 필수 | 사용자가 요청한 경우에만 삭제한다 |
| AutoCAD 원본 도면 덮어쓰기 | 필수 | 기본은 사본에 저장한다 |
| 브리핑 및 인수인계 문서 생성 | 불필요 | 자동 실행 |

---

## 3. 기능 1 — 업무 기억 (Work Memory) ⏳

### 3.1 목적
현재 대화만 처리하는 데 그치지 않고, 이전 업무와 프로젝트 진행 상황을 기억했다가 다음 업무에 활용한다.

### 3.2 기억할 정보
- 진행 중인 프로젝트와 프로젝트별 목표
- 사용자가 지정한 업무 방식과 선호 설정
- 과거에 결정한 제어 방식과 설계 조건
- PLC 기종, CPU 모델, 통신 방식, 디바이스 주소
- SCADA 태그와 통신 설정
- AutoCAD 도면 작업 조건
- 완료된 업무와 미완료 업무 (→ `tasks` 테이블)
- 과거 오류와 해결 방법
- 업무별 주요 변경 이력

### 3.3 데이터베이스 테이블

**`projects`**

| 컬럼 | 타입 | 설명 |
|---|---|---|
| project_id | TEXT PK | 프로젝트 ID |
| name | TEXT | 프로젝트 이름 |
| goal | TEXT | 프로젝트 목표 |
| status | TEXT | `active` / `paused` / `closed` |
| current_stage | TEXT | 마지막 진행 단계 |
| summary_path | TEXT | `memory/projects/<project_id>.md` |
| created_at / updated_at | TEXT | |

**`memories`**

| 컬럼 | 타입 | 설명 |
|---|---|---|
| memory_id | INTEGER PK | |
| project_id | TEXT FK | 프로젝트와 무관한 공통 기억이면 NULL |
| category | TEXT | `preference` / `decision` / `plc` / `scada` / `autocad` / `change_log` |
| key | TEXT | 예: `plc.cpu_model`, `scada.tag.TEMP_01` |
| value | TEXT | 기억 내용 |
| source | TEXT | 출처 (대화, 메일 ID, 파일 경로 등) |
| status | TEXT | `active` / `superseded` / `pending_confirm` / `deleted` |
| last_verified_at | TEXT | 마지막으로 유효성을 확인한 시각 |
| created_at / updated_at | TEXT | 마지막 수정 날짜 |

- `UNIQUE(project_id, key)` 조건은 `status = 'active'`인 기억에만 적용한다. 같은 키에 유효한 값은 하나만 존재한다.

**`memory_changes`** (충돌 확인 대기열)

| 컬럼 | 타입 | 설명 |
|---|---|---|
| change_id | INTEGER PK | |
| memory_id | INTEGER FK | 대상 기억 |
| old_value / new_value | TEXT | 변경 전후 값 |
| source | TEXT | 새 정보의 출처 |
| status | TEXT | `pending` / `approved` / `rejected` |
| requested_at / decided_at | TEXT | |

**`issues`** (오류와 해결 방법)

| 컬럼 | 타입 | 설명 |
|---|---|---|
| issue_id | INTEGER PK | |
| project_id | TEXT FK | |
| domain | TEXT | `plc` / `scada` / `autocad` / `email` / `system` |
| symptom | TEXT | 증상 |
| cause | TEXT | 원인 |
| resolution | TEXT | 해결 방법 |
| status | TEXT | `open` / `resolved` |
| occurred_at / resolved_at | TEXT | |

### 3.4 저장 및 조회 방식
- **저장**: 구조화된 정보는 SQLite(`data/nana.db`)에 저장한다. 사람이 읽는 프로젝트 요약은 `memory/projects/<project_id>.md`에 둔다.
- **Markdown 요약 갱신**: DB가 기준(원본)이다. Markdown은 DB 내용으로 다시 생성하며, 직접 편집한 내용과 충돌하면 사용자에게 확인한다.
- **조회**: 프로젝트 이름이나 별칭, 키워드로 `projects`를 찾은 다음, 관련 `memories`, `tasks`, `issues`를 함께 조회한다.

### 3.5 기억 관리 규칙
1. 새 정보의 키가 기존 `active` 기억과 같고 값이 다르면 **덮어쓰지 않는다**.
2. `memory_changes`에 `pending`으로 등록하고 변경 전후를 사용자에게 보여준다.
3. 사용자가 승인하면 기존 기억은 `superseded`로 바꾸고 새 기억을 `active`로 만든다. 거절하면 기존 기억을 그대로 둔다.
4. 모든 기억에 출처(`source`)와 마지막 수정 날짜를 기록한다.
5. `last_verified_at`이 기준 기간(설정값, 기본 90일)보다 오래되면 사용할 때 "현재도 유효한지" 사용자에게 확인한다.
6. 사용자가 삭제를 요청하면 `status = 'deleted'`로 바꾸고 조회 대상에서 제외한다. 완전 삭제를 요청하면 행을 지운다.

### 3.6 업무 재개 기능
사용자가 과거 프로젝트를 다시 언급하면 관련 기록을 찾아 다음 순서로 정리한다.

1. 이전 작업 내용 — `projects.summary_path`, 최근 `task_history`
2. 마지막 진행 단계 — `projects.current_stage`
3. 확정된 사항 — `memories` 중 `active`인 `decision`
4. 미완료 사항 — `tasks` 중 `status != 'done'`
5. 발생했던 오류와 해결 방법 — `issues`
6. 다음 작업 권장 단계 — 위 내용을 바탕으로 제안 (제안이라는 점을 표시함)

### 3.7 오류 처리
- DB 파일이 없거나 손상되면: 새로 만들지 않고 사용자에게 알린다. 백업(`data/backup/`)이 있으면 복구할지 제안한다.
- 프로젝트를 특정할 수 없으면: 후보 목록을 보여주고 사용자에게 선택을 요청한다.

### 3.8 테스트 시나리오
| # | 상황 | 기대 결과 |
|---|---|---|
| M-1 | 새 프로젝트의 PLC CPU 모델 저장 | `memories`에 `active`로 저장되고 출처와 날짜가 기록됨 |
| M-2 | 같은 키에 다른 CPU 모델 입력 | 덮어쓰지 않고 `memory_changes`에 `pending` 등록, 변경 전후 비교 표시 |
| M-3 | M-2를 승인 | 기존 값은 `superseded`, 새 값은 `active` |
| M-4 | 프로젝트 이름으로 업무 재개 요청 | 6개 항목이 모두 포함된 정리 결과 출력 |
| M-5 | 기억 삭제 요청 | 조회 결과에서 제외됨 |
| M-6 | 90일 지난 기억 사용 | 유효성 확인 질문이 표시됨 |

---

## 4. 기능 2 — 메일 중복 방지 (Email Deduplication) ⏳

### 4.1 목적
Gmail에서 같은 메일을 반복해서 수집하거나 같은 업무를 중복 등록하지 않도록 한다.

### 4.2 데이터베이스 테이블

**`emails`**

| 컬럼 | 타입 | 설명 |
|---|---|---|
| message_id | TEXT PK | Gmail Message ID (중복 판단의 기본 키) |
| thread_id | TEXT | Gmail Thread ID |
| sender | TEXT | 발신자 |
| subject | TEXT | 제목 |
| received_at | TEXT | 수신 날짜 및 시간 |
| attachments_fingerprint | TEXT | 첨부파일 이름, 크기, 해시를 합친 식별값 |
| status | TEXT | 아래 처리 상태 코드 |
| task_id | TEXT FK | 등록된 업무 (`tasks.task_id`) |
| linked_to | TEXT | 중복으로 판단된 경우 연결된 원본 `message_id` |
| error_message | TEXT | 오류 내용 |
| collected_at / updated_at | TEXT | |

**`email_status_history`**: `(message_id, old_status, new_status, changed_at, note)`

**`sync_state`**: `(key, value)` — 마지막 수집 시각과 Gmail `historyId`를 저장해서 다음 수집 범위를 정한다.

### 4.3 메일 처리 상태

| 코드 | 한글 표시 | 다음 상태 |
|---|---|---|
| `new` | 신규 | `analyzed`, `error` |
| `analyzed` | 분석 완료 | `task_registered`, `reply_needed`, `done` |
| `task_registered` | 업무 등록 완료 | `reply_needed`, `done` |
| `reply_needed` | 회신 필요 | `reply_drafted` |
| `reply_drafted` | 회신 초안 작성 | `awaiting_approval` |
| `awaiting_approval` | 승인 대기 | `done` (승인 후 발송), `reply_drafted` (수정 요청) |
| `done` | 처리 완료 | — |
| `error` | 오류 | 재처리 시 직전 상태로 복귀 |

### 4.4 처리 규칙
1. `message_id`가 이미 `emails`에 있으면 다시 수집하지 않는다.
2. `thread_id`가 같아도 `message_id`가 새로우면 **새 회신만** 처리한다. 업무는 기존 스레드의 `task_id`에 연결한다.
3. 제목과 발신자가 같아도 `message_id`가 다르면 별도 메일로 취급한다.
4. 메일을 다시 확인해도 `tasks`의 `UNIQUE(source_type, source_ref)` 조건 때문에 업무가 중복 생성되지 않는다.
5. 중복으로 판단된 메일은 **삭제하지 않고** `linked_to`로 기존 기록과 연결한다. (예: 같은 첨부파일과 제목으로 다시 보낸 메일)
6. 상태가 바뀔 때마다 `email_status_history`에 기록한다.

### 4.5 실행 조건
- 정기 브리핑 직전에 실행하고, 사용자가 요청할 때도 실행한다.
- 수집 범위는 `sync_state`의 마지막 `historyId` 이후로 한다. 첫 실행 시에는 설정한 기간(기본 7일)만 수집한다.

### 4.6 오류 처리
- Gmail API 인증 실패나 네트워크 오류가 나면 수집을 중단하고 `sync_state`를 갱신하지 않는다. 다음 실행 때 같은 범위를 다시 수집한다.
- 개별 메일 분석에 실패하면 해당 메일만 `error`로 표시하고 나머지는 계속 처리한다.

### 4.7 사용자 승인 조건
- 회신 발송은 항상 승인이 필요하다. 초안은 `04_Email_Reply/`에 저장한다.
- 메일 삭제나 보관(archive)은 NANA가 하지 않는다.

### 4.8 테스트 시나리오
| # | 상황 | 기대 결과 |
|---|---|---|
| E-1 | 같은 메일을 두 번 수집 | `emails` 1건, `tasks` 1건 |
| E-2 | 기존 스레드에 새 회신 도착 | 새 메시지만 추가되고 기존 `task_id`에 연결됨 |
| E-3 | 제목과 발신자는 같고 Message ID가 다름 | 별도 메일로 저장됨 |
| E-4 | 수집 중 네트워크 끊김 | `sync_state` 유지, 재실행 시 누락 없음 |
| E-5 | 회신 초안 작성 | 상태가 `reply_drafted` → `awaiting_approval`로 바뀌고 발송되지 않음 |

---

## 5. 기능 3 — 업무 인수인계 (Daily Handover) ⏳

### 5.1 목적
하루 동안 진행한 업무를 정리하고, 미완료 업무를 다음 근무일로 연결한다.

### 5.2 퇴근 전 인수인계 (17:30 브리핑에 포함)
- 오늘 완료한 업무, 진행 중인 업무, 미완료 업무, 보류된 업무
- 업무별 진행률
- 발생한 문제와 해결 여부
- 다음 근무일 우선 처리 항목
- 회신하지 않은 중요 메일
- 다음 날 예정된 일정

### 5.3 데이터베이스 테이블

**`handovers`**

| 컬럼 | 타입 | 설명 |
|---|---|---|
| handover_date | TEXT PK | 인수인계 기준일 |
| next_workday | TEXT | 다음 근무일 |
| file_path | TEXT | `reports/daily/YYYY-MM-DD_업무인수인계.md` |
| status | TEXT | `created` / `failed` / `created_late` |
| created_at | TEXT | |

**`handover_items`**: `(handover_date, task_id, status_at_handover, progress_at_handover, carried_over)` — 그날의 업무 상태를 스냅숏으로 남긴다.

### 5.4 다음 근무일 업무 연결 규칙
1. 미완료 업무는 **기존 `task_id`를 그대로 유지**한 채 다음 근무일 목록에 반영한다. 새 업무를 만들지 않는다.
2. `carried_over_count`를 1 올린다.
3. `due_date`가 지난 업무는 `delayed`로 표시한다.
4. 일정이 바뀌면 기존 일정과 변경 일정을 함께 표시한다.
5. `priority`가 1~2인 업무는 다음 날 08:30 브리핑에서 다시 안내한다.
6. 다음 근무일 계산은 주말과 설정 파일의 휴일 목록을 제외한다.

### 5.5 인수인계 문서
- 파일명: `YYYY-MM-DD_업무인수인계.md`
- 저장 위치: `reports/daily/`
- 구성:
  1. 당일 업무 요약
  2. 완료 업무
  3. 미완료 업무
  4. 문제 및 특이사항
  5. 다음 날 우선 업무
  6. 중요 메일 및 회신 대기
  7. 프로젝트별 진행 상황

### 5.6 오류 처리
- 같은 날짜의 인수인계 문서가 이미 있으면 덮어쓰지 않고 사용자에게 확인한다.
- 17:30에 PC가 꺼져 있어 만들지 못했으면, 다음 실행 때 누락을 감지해서 해당 날짜 기준으로 만들고 `created_late`로 표시한다. (6.6 누락 처리 참고)

### 5.7 테스트 시나리오
| # | 상황 | 기대 결과 |
|---|---|---|
| H-1 | 미완료 업무 3건이 있는 날 17:30 | 문서 생성, 다음 근무일 목록에 같은 ID로 3건 반영 |
| H-2 | 금요일 인수인계 | 다음 근무일이 월요일로 계산됨 |
| H-3 | 마감일 지난 업무 | `delayed`로 표시됨 |
| H-4 | 같은 날 두 번 실행 | 문서와 업무가 중복 생성되지 않음 |

---

## 6. 기능 5 — 정기 브리핑 (Daily Briefing) ⏳

> 인수인계와 바로 이어지는 기능이라 작업 검증(기능 4)보다 먼저 설명합니다.

### 6.1 목적
매일 한국 시간(Asia/Seoul) 기준으로 하루 3회 정기 브리핑을 한다.

| 구분 | 실행 시간 | 목적 | 파일명 |
|---|---:|---|---|
| 아침 브리핑 | 08:30 | 당일 업무 준비 | `YYYY-MM-DD_0830_아침브리핑.md` |
| 점심 브리핑 | 12:00 | 오전 업무 점검 | `YYYY-MM-DD_1200_점심브리핑.md` |
| 퇴근 전 브리핑 | 17:30 | 업무 마감 및 인수인계 | `YYYY-MM-DD_1730_퇴근전브리핑.md` |

저장 위치: `reports/daily/`

### 6.2 브리핑 내용

**08:30 아침 브리핑**
- 오늘 날짜와 날씨
- Google Calendar 오늘 일정
- 중요 Gmail과 회신이 필요한 메일
- 오늘 마감 업무
- 진행 중인 프로젝트
- 우선순위 TOP 3
- 준비해야 할 자료와 장비
- 전날 미완료 업무 (인수인계에서 넘어온 업무)

**12:00 점심 브리핑**
- 오전 완료 업무와 미완료 업무
- 새로 도착한 중요 메일
- 오후 일정
- 오늘 마감 업무
- 일정과 업무 변경 사항
- 오후 우선 처리 업무

**17:30 퇴근 전 브리핑**
- 오늘 완료 업무, 미완료 및 보류 업무
- 중요 메일 회신 여부
- 프로젝트 진행 상황
- 다음 근무일 일정과 다음 날 우선 처리 업무
- 업무 인수인계 문서 생성 (기능 3 실행)

모든 브리핑 문서 맨 위에 **생성 시각**과 **데이터 조회 시각**(Gmail, Calendar 각각)을 적는다.

### 6.3 데이터베이스 테이블

**`briefing_runs`**

| 컬럼 | 타입 | 설명 |
|---|---|---|
| run_id | INTEGER PK | |
| briefing_date | TEXT | 브리핑 기준일 |
| slot | TEXT | `morning` / `lunch` / `evening` |
| scheduled_at | TEXT | 예정 시각 |
| started_at / finished_at | TEXT | 실제 실행 시각 |
| gmail_fetched_at / calendar_fetched_at | TEXT | 데이터 조회 시각 |
| status | TEXT | `running` / `success` / `partial` / `failed` / `missed` / `late` |
| file_path | TEXT | 생성된 문서 경로 |
| error_message | TEXT | |

- `UNIQUE(briefing_date, slot)` 조건으로 같은 시간대 브리핑이 두 번 실행되지 않게 한다.

### 6.4 실행 방식
- Windows 작업 스케줄러에 08:30, 12:00, 17:30 작업을 등록하는 방식을 기본으로 한다. (향후 구현)
- 작업 스케줄러 옵션: "예약된 시작 시간을 놓친 경우 가능한 한 빨리 작업 시작" 켜기, "작업을 실행하기 위해 절전 모드 해제"는 선택.
- 스케줄러와 별개로 PC를 켜거나 로그인할 때 **누락 점검**을 한 번 실행한다.

### 6.5 중복 실행 방지
1. 실행을 시작하면 `briefing_runs`에 `(오늘, slot)` 행을 `running`으로 넣는다.
2. 이미 행이 있고 상태가 `success`, `partial`, `late`, `running` 중 하나이면 바로 종료한다.
3. `running` 상태가 설정 시간(기본 30분) 넘게 지속되면 비정상 종료로 보고 `failed`로 바꾼 뒤 다시 실행할 수 있게 한다.

### 6.6 누락 감지 및 재실행 정책
실행할 때마다 오늘(필요하면 전날 17:30 포함) 지나간 시간대를 점검한다.

| 경우 | 처리 |
|---|---|
| 예정 시각부터 `grace_minutes`(기본 60분) 이내 | 늦게라도 정상 실행하고 `late`로 표시 |
| 유예 시간이 지났고 다음 시간대가 아직 안 옴 | 브리핑은 보내지 않고 `missed`로 기록, 누락 보고서 생성 |
| 유예 시간이 지났고 다음 시간대가 이미 됨 | 지난 브리핑은 `missed`, 현재 시간대 브리핑에 "누락된 브리핑 있음" 안내 |
| 17:30 브리핑 누락 | 브리핑은 `missed`, **인수인계 문서는 반드시 생성**(`created_late`) — 다음 날 업무 연결에 필요하므로 |

- 누락된 브리핑은 **중복 발송하지 않는다.**
- 누락 보고서 파일명: `YYYY-MM-DD_HHMM_브리핑누락보고.md` (`reports/daily/`)

### 6.7 오류 처리
- Gmail이나 Calendar 조회에 실패하면 해당 항목을 **확인 불가**로 표시하고 나머지로 브리핑을 만든다. 상태는 `partial`이다.
- 날씨 정보를 가져오지 못하면 확인 불가로 표시한다. (추측하지 않음)
- 파일 저장에 실패하면 `failed`로 기록하고 다음 실행 때 다시 시도한다.

### 6.8 테스트 시나리오
| # | 상황 | 기대 결과 |
|---|---|---|
| B-1 | 08:30 정상 실행 | 아침 브리핑 파일 생성, `success` |
| B-2 | 08:30 브리핑을 두 번 실행 | 두 번째 실행은 바로 종료됨 |
| B-3 | 09:10에 PC 켜짐 | 아침 브리핑을 `late`로 실행 |
| B-4 | 11:00에 PC 켜짐 | 아침 브리핑 `missed`, 누락 보고서 생성, 발송 안 함 |
| B-5 | 전날 17:30에 PC 꺼짐, 다음 날 08:00에 켜짐 | 전날 인수인계 문서 `created_late` 생성 |
| B-6 | Gmail 인증 만료 상태 | 메일 항목 확인 불가, 브리핑 `partial` |
| B-7 | 서버 시간대가 UTC인 PC | 모든 시각이 Asia/Seoul 기준으로 계산됨 |

---

## 7. 기능 4 — 작업 검증 (Work Validation) ⏳

### 7.1 목적
NANA가 작성하거나 수정한 결과물을 사용자에게 전달하기 전에 직접 검증한다.

### 7.2 분야별 검증 항목

**PLC** (`01_Electrical_PLC_Summary/`)
- PLC 기종과 CPU 호환성
- I/O 주소 중복과 누락
- 디바이스 중복 사용
- LD/IL 명령어 작성 규칙
- 인터록과 운전 조건
- 타이머와 카운터 설정
- 입출력 동작 논리
- 비정상 상황과 복귀 조건
- 주석과 실제 프로그램 내용 일치 여부
- ⚠️ 실제 PLC 다운로드와 설비 운전은 별도 승인을 받아야 한다. (NANA가 직접 실행하지 않음)

**SCADA** (`02_SCADA_Summary/`)
- 태그 이름과 주소
- 통신 설정
- 데이터 형식
- 온도·습도 등 스케일링
- 실제 데이터와 시뮬레이션 데이터 구분
- 알람과 이력 저장 조건
- 통신 장애 시 표시와 복구 조건

**AutoCAD** (`06_AutoCAD_Summary/`)
- 도면 단위와 축척
- 레이어 이름과 속성
- 좌표와 배치
- 블록과 외부 참조
- 중복 객체와 누락 객체
- 도면 파일 열기 및 저장 가능 여부
- 원본 파일 보존 여부

**문서 및 보고서** (브리핑, 인수인계, 메일 초안 포함)
- 파일명 규칙
- 날짜와 시간
- 표와 데이터 누락
- 수치와 단위
- 중복 내용
- 최종 저장 경로

### 7.3 검증 결과 상태

| 코드 | 표시 | 조건 |
|---|---|---|
| `verified` | 검증 완료 | 모든 항목을 실제로 검사했고 모두 통과 |
| `partial` | 일부 검증 완료 | 일부 항목을 검사하지 못함 (도구나 정보 부족) |
| `failed` | 검증 실패 | 하나 이상 실패 |
| `needs_user` | 사용자 확인 필요 | 사람이 판단해야 하는 항목이 있음 (예: 인터록 의도) |

- **검사하지 않은 항목을 검증 완료로 표시하지 않는다.** 검사하지 않은 항목이 하나라도 있으면 전체 결과는 `partial` 이하이다.

### 7.4 데이터베이스 테이블

**`validations`**: `(validation_id, task_id, domain, target_path, overall_status, round, validated_at)`

**`validation_items`**

| 컬럼 | 타입 | 설명 |
|---|---|---|
| validation_id | INTEGER FK | |
| check_name | TEXT | 예: `plc.io_duplicate` |
| result | TEXT | `pass` / `fail` / `skipped` / `needs_user` |
| location | TEXT | 발생 위치 (예: 스텝 번호, 태그명, 레이어명) |
| detail | TEXT | 오류 내용 |
| fix | TEXT | 수정 방법 |

### 7.5 오류 처리 및 재검증
1. 실패 항목마다 오류 내용, 발생 위치, 수정 방법을 기록한다.
2. 수정한 뒤 `round`를 1 올려서 다시 검증한다.
3. 정해진 횟수(기본 3회)를 넘겨도 실패하면 `failed` 상태로 사용자에게 전달하고 남은 문제를 보여준다.

### 7.6 테스트 시나리오
| # | 상황 | 기대 결과 |
|---|---|---|
| V-1 | I/O 주소가 중복된 PLC 프로그램 | `failed`, 중복 주소와 위치 표시 |
| V-2 | 스케일링 정보가 없는 SCADA 태그 | `partial` 또는 `needs_user` (절대 `verified` 아님) |
| V-3 | AutoCAD 원본 경로에 저장하려고 함 | 저장 중단, 승인 요청 |
| V-4 | 파일명 규칙이 틀린 브리핑 문서 | `failed`, 수정 후 재검증해서 `verified` |

---

## 8. 기능 간 연동 방식

```
[작업 스케줄러 / PC 켜짐]
        │
        ▼
 정기 브리핑(5) ── 누락 점검 → briefing_runs
        │
        ├─▶ 메일 수집(2) ── 중복 확인 → emails ──▶ tasks (업무 등록)
        ├─▶ 일정 조회 ── Google Calendar
        ├─▶ 업무 기억(1) ── projects / memories / tasks / issues 조회
        │
        ├─▶ 브리핑 문서 작성 ──▶ 작업 검증(4) ──▶ reports/daily/ 저장
        │
        └─(17:30)─▶ 인수인계(3) ── 미완료 업무 연결(task_id 유지)
                                  └─▶ 다음 날 08:30 브리핑에 반영
```

| 출발 | 도착 | 연결 내용 |
|---|---|---|
| 메일 중복 방지 | 업무 기억 | 메일에서 나온 업무를 `tasks`에 등록하고 프로젝트와 연결 |
| 메일 중복 방지 | 정기 브리핑 | `reply_needed`, `awaiting_approval` 상태 메일을 브리핑에 표시 |
| 업무 기억 | 정기 브리핑 | 진행 중인 프로젝트, 우선순위, 미완료 업무 제공 |
| 정기 브리핑 | 인수인계 | 17:30 브리핑이 인수인계 생성을 호출 |
| 인수인계 | 정기 브리핑 | 넘겨진 업무가 다음 날 08:30 브리핑의 "전날 미완료 업무"가 됨 |
| 인수인계 | 업무 기억 | 하루 진행 상황을 `task_history`와 프로젝트 요약에 반영 |
| 작업 검증 | 전체 | 모든 결과물(브리핑, 인수인계, 메일 초안, PLC/SCADA/AutoCAD)을 전달 전에 검증 |
| 작업 검증 | 업무 기억 | 발견한 오류와 해결 방법을 `issues`에 기록 |

---

## 9. 설정 파일

- `config/briefing.yaml` — 정기 브리핑, 누락 감지, 인수인계 설정 예시 (값 설명은 파일 안의 주석 참고)
- 계정 정보와 토큰은 이 파일에 넣지 않는다. `Ai-Agent/config/`의 환경변수로 관리한다.

---

## 10. 다음 구현 순서 (제안)

1. SQLite 스키마 생성 스크립트 (`tasks`, `projects`, `memories` 등)
2. Gmail, Google Calendar 연동과 메일 중복 방지
3. 정기 브리핑 생성기와 `briefing_runs` 기반 중복/누락 처리
4. 인수인계 생성과 다음 근무일 업무 연결
5. 문서 검증부터 시작해서 PLC, SCADA, AutoCAD 검증 순서로 확장
6. Windows 작업 스케줄러 등록 (사용자 승인 후)
