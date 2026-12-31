# Ai-Agent — NANA 시스템 운영 가이드

AI 업무 비서 **나나(NANA)** 의 폴더 구성과 운영 방법을 안내하는 최상위 문서입니다.
기능별 상세 설계는 각 폴더의 문서에 있고, 이 문서는 전체 구조와 문서 위치만 안내합니다.

- 문서 기준일: 2026-12-17 (1장·3장 갱신: 2026-12-29, 3장 04_Trend 갱신: 2026-12-31)
- 기준 시간대: Asia/Seoul

---

## 1. 현재 상태

2026-12-29 기준입니다.

| 구분 | 상태 |
|---|---|
| 폴더 구조 | ✅ workspace 6개 폴더 (2026-12-29 재구성, 3장) |
| 설계 문서 및 규칙 문서 | ✅ 작성 완료 (아래 2장, `01_Daily_Briefing/skill/`) |
| 설정 파일 (`config/`) | ✅ 메일, 캘린더, 날씨, 노션 브리핑 설정 작성됨 (3장) / ⏳ `settings.json` 아직 없음 |
| 메일 수집·요약 (네이버, Gmail) | ✅ 읽기 전용 수집, `/email:summary:daily`로 요약 후 노션 "메일 요약"에 기록 |
| 메일 발송·임시저장 (네이버) | ✅ 메일마다 사용자 승인 후 발송, 네이버 임시보관함 저장 |
| 일정 관리 (구글 캘린더, 노션 캘린더) | ✅ 조회·등록·수정·삭제 (변경은 사용자 승인 후) / ⚠️ 구글 로그인 앱이 테스트 모드라 약 7일마다 다시 로그인 필요 |
| 날씨 (서울, OpenWeather) | ✅ 현재 날씨·예보·대기질 조회 |
| Daily Briefing | ✅ `/briefing`으로 메일·일정·날씨 종합 후 노션 "데일리 브리핑 0930"에 기록 (사용자가 시킬 때만) |
| 정기 자동 브리핑 (하루 3회), 업무 기억 DB, 인수인계, 작업 검증 | ⏳ 설계만 완료 ([01_Daily_Briefing README](workspace/01_Daily_Briefing/README.md)), 구현 안 됨 |
| `02` ~ `06` 업무 폴더 | ⏳ 폴더만 있음, 기능 없음 |

> ✅ 실제로 만들어져 동작하는 것, ⏳ 아직 없거나 동작하지 않는 것, ⚠️ 동작하지만 주의할 점이 있는 것.

---

## 2. 주요 문서

| 문서 | 내용 |
|---|---|
| [system/ai_style.md](system/ai_style.md) | 나나의 말투, 행동 원칙, 금지 사항 |
| [system/about_me.md](system/about_me.md) | 사용자 업무 분야(PLC, SCADA, AutoCAD)와 업무 스타일 |
| [workspace/01_Daily_Briefing/README.md](workspace/01_Daily_Briefing/README.md) | 업무 기억, 메일 중복 방지, 인수인계, 작업 검증, 정기 브리핑 설계 |
| [workspace/01_Daily_Briefing/config/briefing.yaml](workspace/01_Daily_Briefing/config/briefing.yaml) | 정기 브리핑 설정 예시 |

위 4개 문서는 프로젝트 최상위 `CLAUDE.md`에서 `@경로`로 연결되어 있어, Claude Code를 시작할 때 자동으로 불러옵니다.
이 README는 자동 로드 대상이 아닙니다.

---

## 3. 폴더 구조

```
Ai-Agent/
├── README.md                      ← 이 문서
│
├── config/                        ← 계정·시스템 설정 (비밀 정보, Git 제외)
│   ├── email.env                  ← 메일 계정 (네이버, 구글), 노션 "메일 요약"
│   ├── calender.env               ← 구글 캘린더 OAuth 클라이언트, 노션 캘린더
│   ├── calender_token.env         ← 구글 캘린더 로그인 토큰
│   ├── client.json                ← 구글 OAuth 클라이언트 파일
│   ├── weather.env                ← OpenWeather API
│   └── briefing.env               ← 노션 "데일리 브리핑 0930"
│
├── system/                        ← 나나의 기본 규칙
│   ├── ai_style.md                ← AI 비서 말투 및 업무 규칙
│   └── about_me.md                ← 사용자 업무 스타일 및 정보
│
└── workspace/                     ← 업무 결과물
    ├── 01_Daily_Briefing/         ← 메일 요약, 메일 초안·임시저장, 일정 브리핑, 일정 등록·삭제
    ├── 02_Image/                  ← 이미지 저장·관리, 캡처본 관리, 디자인 시스템 요약
    ├── 03_Reports/                ← 회의록 작성, 이력서 및 각종 문서 관리
    ├── 04_Trend/                  ← 자료 조사·정리, 관련 업무 자동화
    │   ├── scripts/               ← 업무용 json, js 파일
    │   ├── skills/                ← 업무 지침 md 파일
    │   ├── image/                 ← 추가 자료 첨부용 이미지
    │   ├── data/                  ← 노션에 요약하기 전 작성한 내용 (날짜별)
    │   ├── tools/                 ← 실행 파일
    │   └── result/                ← PDF, TXT 등 결과물
    ├── 05_Accounting/             ← 영수증 처리, 계약 자료, 회계 업무 관리
    └── 06_Kakao/                  ← 카카오톡 기반 자료 수집·정리
```

- `01_Daily_Briefing/`의 하위 구조는 [해당 README](workspace/01_Daily_Briefing/README.md)의 1장을 참고합니다.
- `04_Trend/`는 2026-12-31에 하위 폴더 6개로 나눴습니다. 빈 폴더에는 Git에 올라가도록 `.gitkeep`이 들어 있습니다.
- `04_Trend/result/`에는 `2027_새해_지역_이벤트가_분석_리포트.pdf`가 있습니다.

---

## 4. 운영 규칙

### 4.1 보안
- 메일 계정과 비밀번호 같은 비밀 정보는 `config/email.env`에만 둡니다.
- `config/*.env` 파일은 외부에 공유하거나 Git에 올리지 않습니다. 최상위 `.gitignore`에 제외 규칙이 들어 있습니다.
- 다른 폴더의 문서나 설정 파일에는 비밀 정보를 적지 않습니다.

### 4.2 파일 관리
- 파일명은 `YYYY-MM-DD_주제.확장자` 형식을 기본으로 합니다. (`system/about_me.md` 8장)
- 원본 파일은 덮어쓰거나 삭제하지 않고, 수정은 별도 작업본으로 진행합니다.
- 지난 자료는 삭제하지 않습니다. (보관 전용 폴더는 2026-12-29 구조 변경 때 없어짐)
- `06_Kakao/`에는 카카오톡에서 수집한 자료와 정리 결과를 둡니다.

### 4.3 승인이 필요한 작업
메일 발송, 일정 변경, PLC 다운로드와 설비 운전, 파일 삭제와 덮어쓰기는 사용자 승인 후에만 실행합니다.
자세한 기준은 [ai_style.md](system/ai_style.md) 2.3장과 [01_Daily_Briefing README](workspace/01_Daily_Briefing/README.md) 2.3장을 따릅니다.

---

## 5. 문서를 추가하거나 바꿀 때

1. 새 업무 폴더는 `workspace/` 아래에 `번호_영문이름/` 형식으로 만듭니다.
2. 나나가 항상 따라야 하는 규칙 문서는 `system/`에 두고, 최상위 `CLAUDE.md`에 `@Ai-Agent/...` 경로를 추가합니다.
3. 폴더 이름을 바꾸면 `CLAUDE.md`의 `@경로`와 각 README의 경로 설명도 함께 고칩니다.
4. 이 README의 3장 폴더 구조와 1장 현재 상태를 실제 구조에 맞게 갱신합니다.
