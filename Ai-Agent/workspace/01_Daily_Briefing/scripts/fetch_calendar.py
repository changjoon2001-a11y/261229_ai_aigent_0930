"""
구글 캘린더 조회·등록·수정 스크립트 (NANA)

- Ai-Agent/config/calender.env 에서 GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REDIRECT_URI 를 읽는다.
- 권한: 캘린더 읽기(calendar.readonly) + 일정 읽기·쓰기(calendar.events). (2026-12-23 사용자 요청으로 확대)
- 기능은 조회, 일정 등록(--create), 일정 수정(--update), 일정 삭제(--delete, 2026-12-23 사용자 요청으로 추가)다.
- 등록·수정·삭제는 기본 실행이 **미리보기만** 하고, --apply 를 붙여야 실제로 반영한다.
  나나는 미리보기를 사용자에게 보여 주고, 그 일정 1건에 대한 명시적인 승인을 받은 뒤에만 --apply 로 실행한다.
  삭제는 1건씩만 하며, 지운 일정은 구글 캘린더 휴지통에서 일정 기간 복구할 수 있다.
- 참석자는 **이름만 텍스트로** 적는다(--attendees). 구글 캘린더 참석자(attendees) 칸은 쓰지 않아 초대 메일이 가지 않는다.
  일정 설명 맨 위 '참석자: ...' 줄과 extendedProperties.private.nana_attendees 에 저장한다. (2026-12-23 사용자 지정)
- 초대 메일 발송은 하지 않는다. (sendUpdates=none)
- 알람: 등록할 때 구글 캘린더 알림을 설정한다. 시각 일정은 24시간 전·1시간 전 팝업 2회, 종일 일정은 알림 없음.
  수정으로 시각 일정 ↔ 종일 일정이 바뀌면 같은 규칙으로 다시 설정한다. --reminders 로 일정별 변경 가능. (2026-12-23 사용자 지정)
- 등록·수정 결과는 05_Today_Schedule_Briefing/calendar_change_log.md 에 남긴다.
- 로그인(--auth) 후 받은 refresh token 은 Ai-Agent/config/calender_token.env 에 저장한다. (*.env 라 Git 제외)
  토큰, 클라이언트 비밀번호, 계정 주소, 참석자 주소는 화면에 출력하지 않는다. Python 표준 라이브러리만 사용한다.

사용법:
    python fetch_calendar.py --auth                 # 최초 로그인 (토큰이 있으면 중단)
    python fetch_calendar.py --auth --reauth        # 권한을 바꿔 다시 로그인 (실패하면 기존 토큰 복구)
    python fetch_calendar.py --check                # 연결과 권한 확인 (일정 내용은 출력 안 함)
    python fetch_calendar.py                        # 오늘(Asia/Seoul) 일정
    python fetch_calendar.py --date 2026-12-24      # 특정 날짜 일정
    python fetch_calendar.py --days 7               # 오늘부터 7일간 일정
    python fetch_calendar.py --create --title "회의" --start "2026-12-24 14:00" --end "2026-12-24 15:00"
        # 등록 미리보기 (종일 일정은 --start 2026-12-24). 실제 등록은 --apply 추가
    python fetch_calendar.py --create ... --repeat "RRULE:FREQ=WEEKLY;BYDAY=WE"
        # 반복 일정 등록 (2026-12-23 추가). 반복 일정의 수정·삭제는 아직 지원하지 않음
    python fetch_calendar.py --update <일정 ID> --start "2026-12-24 15:00" --end "2026-12-24 16:00"
        # 수정 미리보기 (바꿀 항목만 지정). 실제 수정은 --apply 추가
    python fetch_calendar.py --delete <일정 ID>
        # 삭제 미리보기. 실제 삭제는 --apply 추가
"""

import argparse
import base64
import hashlib
import http.server
import json
import secrets
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
CONFIG = Path(__file__).resolve().parents[3] / "config"
CLIENT_ENV = CONFIG / "calender.env"
TOKEN_ENV = CONFIG / "calender_token.env"
TOKEN_BAK = CONFIG / "calender_token.env.bak"
CHANGE_LOG = Path(__file__).resolve().parents[1] / "05_Today_Schedule_Briefing" / "calendar_change_log.md"
SCOPE_READ = "https://www.googleapis.com/auth/calendar.readonly"
SCOPE_EVENTS = "https://www.googleapis.com/auth/calendar.events"
SCOPES = f"{SCOPE_READ} {SCOPE_EVENTS}"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/calendar/v3"
AUTH_TIMEOUT_SEC = 300


def load_env(path: Path) -> dict:
    values = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def client_config() -> dict:
    env = load_env(CLIENT_ENV)
    missing = [k for k in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REDIRECT_URI") if not env.get(k)]
    if missing:
        raise SystemExit(f"[오류] calender.env 에 값이 없는 항목: {', '.join(missing)}")
    return env


def post_form(url: str, fields: dict) -> dict:
    data = urllib.parse.urlencode(fields).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = json.loads(e.read().decode() or "{}")
        raise SystemExit(f"[실패] 구글 인증 서버 응답 {e.code}: {body.get('error')} {body.get('error_description', '')}")


def api(method: str, path: str, token: str, params: dict = None, body: dict = None) -> dict:
    url = f"{API}{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
    headers = {"Authorization": f"Bearer {token}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}  # DELETE 는 빈 응답
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode()).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        raise SystemExit(f"[실패] 캘린더 API 응답 {e.code}: {msg}")


# ---------- 로그인 (OAuth 설치형 앱 + PKCE, 루프백 주소) ----------

def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def oauth_login(cfg: dict) -> dict:
    """브라우저 로그인 → 토큰 응답(dict) 반환. 실패하면 None."""
    parsed = urllib.parse.urlparse(cfg["GOOGLE_REDIRECT_URI"].rstrip("/"))
    port = parsed.port or free_port()
    redirect_uri = f"{parsed.scheme}://{parsed.hostname}:{port}/"
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": cfg["GOOGLE_CLIENT_ID"], "redirect_uri": redirect_uri, "response_type": "code",
        "scope": SCOPES, "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" in q or "error" in q:
                result.update({k: v[0] for k, v in q.items()})
                ok = "code" in q and q.get("state", [""])[0] == state
                msg = "NANA 캘린더 연결: 허용이 완료되었습니다. 이 창을 닫아도 됩니다." if ok \
                    else "NANA 캘린더 연결: 허용되지 않았습니다. 터미널 안내를 확인하세요."
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(f"<html><body><p>{msg}</p></body></html>".encode("utf-8"))
            else:
                self.send_response(404)
                self.end_headers()

        def log_message(self, *a):  # 접속 로그(코드 포함) 출력 안 함
            pass

    server = http.server.HTTPServer(("127.0.0.1", port), Handler)
    server.timeout = AUTH_TIMEOUT_SEC
    print("[안내] 브라우저에서 구글 로그인 화면이 열립니다. 계정을 선택하고 '허용'을 눌러 주세요. (5분 안에)")
    print("[안내] 권한 화면에 체크박스가 있으면 캘린더 항목을 모두 체크해 주세요.")
    sys.stdout.flush()
    if not webbrowser.open(url):  # 주소에 클라이언트 ID가 들어 있어 화면에 출력하지 않는다
        server.server_close()
        print("[실패] 브라우저를 열지 못했습니다.")
        return None
    deadline = datetime.now() + timedelta(seconds=AUTH_TIMEOUT_SEC)
    while not result and datetime.now() < deadline:
        server.handle_request()
    server.server_close()

    if not result:
        print("[실패] 5분 안에 허용이 완료되지 않았습니다.")
        return None
    if "error" in result:
        print(f"[실패] 구글 로그인에서 허용되지 않았습니다: {result['error']}")
        return None
    if result.get("state") != state:
        print("[실패] 응답 확인값(state)이 맞지 않아 중단했습니다.")
        return None
    return post_form(TOKEN_URL, {
        "grant_type": "authorization_code", "code": result["code"], "redirect_uri": redirect_uri,
        "client_id": cfg["GOOGLE_CLIENT_ID"], "client_secret": cfg["GOOGLE_CLIENT_SECRET"],
        "code_verifier": verifier})


def run_auth(reauth: bool) -> int:
    cfg = client_config()
    if TOKEN_ENV.exists() and not reauth:
        raise SystemExit(f"[중단] 토큰 파일이 이미 있습니다: {TOKEN_ENV.name} — 덮어쓰지 않습니다. "
                         "권한을 바꿔 다시 로그인하려면 --reauth 를 함께 쓰세요.")
    if TOKEN_BAK.exists():
        raise SystemExit(f"[중단] 이전 백업 파일이 남아 있습니다: {TOKEN_BAK.name} — 확인 후 정리하세요.")
    backed_up = False
    if TOKEN_ENV.exists():
        TOKEN_ENV.rename(TOKEN_BAK)
        backed_up = True
    tok = None
    try:
        tok = oauth_login(cfg)
    finally:
        refresh = (tok or {}).get("refresh_token")
        if not refresh:
            if backed_up:
                TOKEN_BAK.rename(TOKEN_ENV)
                print("[복구] 새 로그인이 완료되지 않아 기존 토큰을 그대로 되돌렸습니다.")
            else:
                print("[실패] 토큰을 저장하지 않았습니다.")
    if not refresh:
        return 1
    granted = tok.get("scope", "")
    TOKEN_ENV.write_text(
        "# 구글 캘린더 토큰 (fetch_calendar.py --auth 로 생성, "
        f"{datetime.now(KST).strftime('%Y-%m-%d %H:%M')})\n"
        "# 비밀번호처럼 다룰 것. 출력·공유·복사 금지. 연결을 끊으려면 이 파일을 지우고 구글 계정의 '타사 앱 액세스'에서도 해제.\n"
        f"GOOGLE_CALENDAR_REFRESH_TOKEN={refresh}\n"
        f"GOOGLE_CALENDAR_SCOPE={granted}\n", encoding="utf-8")
    if backed_up:
        TOKEN_BAK.unlink()
    print(f"[성공] 로그인 완료. 토큰을 저장했습니다: config/{TOKEN_ENV.name} (값은 표시하지 않음)")
    print(f"[확인] 허용된 권한: {describe_scope(granted)}")
    if SCOPE_EVENTS not in granted.split():
        print("[주의] 일정 쓰기 권한(calendar.events)이 허용되지 않았습니다. 권한 화면에서 체크박스를 확인하세요.")
    return 0


def describe_scope(granted: str) -> str:
    s = granted.split()
    parts = []
    if SCOPE_READ in s:
        parts.append("캘린더 읽기")
    if SCOPE_EVENTS in s:
        parts.append("일정 읽기·쓰기(등록·수정)")
    return ", ".join(parts) or (granted or "확인 불가")


# ---------- 조회 ----------

def access_token() -> str:
    cfg = client_config()
    tok = load_env(TOKEN_ENV).get("GOOGLE_CALENDAR_REFRESH_TOKEN")
    if not tok:
        raise SystemExit("[오류] 토큰이 없습니다. 먼저 --auth 로 로그인하세요.")
    r = post_form(TOKEN_URL, {"grant_type": "refresh_token", "refresh_token": tok,
                              "client_id": cfg["GOOGLE_CLIENT_ID"], "client_secret": cfg["GOOGLE_CLIENT_SECRET"]})
    return r["access_token"]


def fmt_time(v: dict) -> str:
    if "dateTime" in v:
        return datetime.fromisoformat(v["dateTime"]).astimezone(KST).strftime("%Y-%m-%d %H:%M")
    return (v.get("date") or "?") + " 종일"


ATTENDEE_PREFIX = "참석자: "


def text_attendees(e: dict) -> str:
    return (e.get("extendedProperties", {}).get("private", {}) or {}).get("nana_attendees", "")


def strip_attendee_line(desc: str) -> str:
    lines = (desc or "").splitlines()
    if lines and lines[0].startswith(ATTENDEE_PREFIX):
        lines = lines[1:]
    return "\n".join(lines).strip()


def with_attendees(desc: str, names: str) -> str:
    rest = strip_attendee_line(desc)
    head = f"{ATTENDEE_PREFIX}{names}" if names else ""
    return "\n".join(x for x in (head, rest) if x)


DEFAULT_REMINDER_MIN = [1440, 60]  # 24시간 전, 1시간 전


def reminders_for(start: dict, custom: str = None) -> dict:
    """구글 캘린더 알림 설정. custom: '1440,60' 같은 분 단위 목록 또는 'none'."""
    if custom is not None:
        if custom.strip().lower() == "none":
            mins = []
        else:
            try:
                mins = sorted({int(x) for x in custom.split(",") if x.strip()}, reverse=True)
            except ValueError:
                raise SystemExit("[오류] --reminders 는 분 단위 숫자 목록(예: 1440,60) 또는 none 이어야 합니다.")
            if len(mins) > 5 or any(m < 0 or m > 40320 for m in mins):
                raise SystemExit("[오류] 알림은 최대 5개, 0~40320분(4주) 범위여야 합니다.")
    else:
        mins = [] if "date" in start else DEFAULT_REMINDER_MIN
    return {"useDefault": False, "overrides": [{"method": "popup", "minutes": m} for m in mins]}


def describe_reminders(e: dict) -> str:
    r = e.get("reminders")
    if not r:
        return "확인 불가"
    if r.get("useDefault"):
        return "캘린더 기본 알림"
    mins = [o.get("minutes") for o in r.get("overrides", [])]
    if not mins:
        return "없음"
    label = lambda m: f"{m // 1440}일 전" if m % 1440 == 0 and m else (f"{m // 60}시간 전" if m % 60 == 0 and m else f"{m}분 전")
    return ", ".join(label(m) for m in sorted(mins, reverse=True))


def print_event(e: dict) -> None:
    print(f"ID: {e.get('id', '?')}")
    print(f"시간: {fmt_time(e.get('start', {}))} ~ {fmt_time(e.get('end', {}))}")
    print(f"제목: {e.get('summary', '(제목 없음)')}")
    if e.get("location"):
        print(f"장소: {e['location']}")
    if text_attendees(e):
        print(f"참석자: {text_attendees(e)}")
    if e.get("attendees"):
        print(f"구글 초대 참석자 수: {len(e['attendees'])}명 (주소는 표시하지 않음)")
    print(f"알림: {describe_reminders(e)}")
    if e.get("recurrence"):
        print(f"반복: {'; '.join(e['recurrence'])}")
    elif e.get("recurringEventId"):
        print(f"반복: 반복 일정의 회차 (원본 ID: {e['recurringEventId']})")
    desc = strip_attendee_line(e.get("description", "")) if text_attendees(e) else e.get("description", "")
    if desc:
        desc = " ".join(desc.split())
        print(f"설명: {desc[:300]}{' …(이하 생략)' if len(desc) > 300 else ''}")


# ---------- 등록·수정 ----------

def parse_when(text: str) -> dict:
    """'YYYY-MM-DD HH:MM' → 시각 일정, 'YYYY-MM-DD' → 종일 일정."""
    text = text.strip()
    try:
        dt = datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=KST)
        return {"dateTime": dt.isoformat(), "timeZone": "Asia/Seoul"}
    except ValueError:
        pass
    try:
        return {"date": datetime.strptime(text, "%Y-%m-%d").date().isoformat()}
    except ValueError:
        raise SystemExit(f"[오류] 시간 형식이 올바르지 않습니다: '{text}' (예: 2026-12-24 14:00 또는 2026-12-24)")


def default_end(start: dict) -> dict:
    if "date" in start:
        return {"date": (date.fromisoformat(start["date"]) + timedelta(days=1)).isoformat()}
    raise SystemExit("[오류] 시각 일정은 --end 가 필요합니다. (종료 시각을 임의로 정하지 않음)")


def check_range(start: dict, end: dict) -> None:
    if ("date" in start) != ("date" in end):
        raise SystemExit("[오류] 시작과 종료는 둘 다 시각이거나 둘 다 날짜(종일)여야 합니다.")
    s = start.get("dateTime") or start.get("date")
    e = end.get("dateTime") or end.get("date")
    if e < s or (e == s and "date" in start):  # 시각 일정은 마감처럼 시작=종료 허용
        raise SystemExit("[오류] 종료가 시작보다 빠를 수 없습니다.")


def write_log(action: str, event: dict, result: str) -> None:
    CHANGE_LOG.parent.mkdir(parents=True, exist_ok=True)
    new = not CHANGE_LOG.exists()
    cell = lambda s: (s or "-").replace("|", "\\|").replace("\n", " ")
    with CHANGE_LOG.open("a", encoding="utf-8") as f:
        if new:
            f.write("# 구글 캘린더 변경 기록\n\n`scripts/fetch_calendar.py --apply` 실행 결과. 설명 본문은 기록하지 않는다.\n\n"
                    "| 시각 | 작업 | 일정 시간 | 제목 | 결과 | 일정 ID |\n|---|---|---|---|---|---|\n")
        f.write("| {} | {} | {} | {} | {} | {} |\n".format(
            datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), action,
            cell(f"{fmt_time(event.get('start', {}))} ~ {fmt_time(event.get('end', {}))}"),
            cell(event.get("summary")), cell(result), cell(event.get("id"))))


def run_create(args, token: str) -> int:
    if not (args.title and args.start):
        raise SystemExit("[오류] 등록에는 --title 과 --start 가 필요합니다.")
    start = parse_when(args.start)
    end = parse_when(args.end) if args.end else default_end(start)
    check_range(start, end)
    body = {"summary": args.title, "start": start, "end": end, "reminders": reminders_for(start, args.reminders)}
    if args.location:
        body["location"] = args.location
    names = (args.attendees or "").strip()
    desc = with_attendees(args.description or "", names)
    if desc:
        body["description"] = desc
    if names:
        body["extendedProperties"] = {"private": {"nana_attendees": names}}
    if args.repeat:
        rule = args.repeat.strip()
        if not rule.startswith("RRULE:FREQ="):
            raise SystemExit("[오류] --repeat 는 'RRULE:FREQ=...' 형식이어야 합니다. (예: RRULE:FREQ=WEEKLY;BYDAY=WE)")
        body["recurrence"] = [rule]
    print("=" * 50)
    print("일정 등록 미리보기 (기본 캘린더)")
    print("=" * 50)
    print_event(body | {"id": "(등록 후 생성)"})
    print("=" * 50)
    if not args.apply:
        print("[미리보기] 등록하지 않았습니다. 사용자 승인 후 --apply 를 붙여 실행하세요.")
        return 0
    created = api("POST", "/calendars/primary/events", token, {"sendUpdates": "none"}, body)
    write_log("등록", created, "성공")
    print(f"[성공] 일정을 등록했습니다. ID: {created.get('id')}")
    print(f"[기록] {CHANGE_LOG}")
    return 0


def run_update(args, token: str) -> int:
    eid = args.update
    before = api("GET", f"/calendars/primary/events/{urllib.parse.quote(eid, safe='')}", token)
    patch = {}
    if args.title:
        patch["summary"] = args.title
    if args.location is not None:
        patch["location"] = args.location
    if args.description is not None or args.attendees is not None:
        names = args.attendees.strip() if args.attendees is not None else text_attendees(before)
        base = args.description if args.description is not None else before.get("description", "")
        patch["description"] = with_attendees(base, names) if (names or text_attendees(before)) else base
        if args.attendees is not None:
            patch["extendedProperties"] = {"private": {"nana_attendees": names}}
    if args.start or args.end:
        start = parse_when(args.start) if args.start else before.get("start", {})
        start = {k: v for k, v in start.items() if k in ("date", "dateTime", "timeZone")}
        if args.end:
            end = parse_when(args.end)
        elif args.start and "date" in start:
            end = default_end(start)
        elif args.start:
            raise SystemExit("[오류] 시작 시각을 바꿀 때는 --end 도 함께 지정하세요. (종료 시각을 임의로 정하지 않음)")
        else:
            end = before.get("end", {})
        end = {k: v for k, v in end.items() if k in ("date", "dateTime", "timeZone")}
        check_range(start, end)
        patch["start"], patch["end"] = start, end
        if ("date" in start) != ("date" in before.get("start", {})) and args.reminders is None:
            patch["reminders"] = reminders_for(start)  # 시각 일정 ↔ 종일 일정 전환 시 알림 규칙 다시 적용
    if args.reminders is not None:
        patch["reminders"] = reminders_for(patch.get("start") or before.get("start", {}), args.reminders)
    if not patch:
        raise SystemExit("[오류] 바꿀 항목(--title, --start, --end, --location, --attendees, --description)을 지정하세요.")
    after = dict(before) | patch
    print("=" * 50)
    print("일정 수정 미리보기 (기본 캘린더)")
    print("=" * 50)
    print("[수정 전]")
    print_event(before)
    print("-" * 50)
    print("[수정 후]")
    print_event(after)
    print("=" * 50)
    if not args.apply:
        print("[미리보기] 수정하지 않았습니다. 사용자 승인 후 --apply 를 붙여 실행하세요.")
        return 0
    updated = api("PATCH", f"/calendars/primary/events/{urllib.parse.quote(eid, safe='')}", token,
                  {"sendUpdates": "none"}, patch)
    write_log("수정", updated, "성공")
    print("[성공] 일정을 수정했습니다.")
    print(f"[기록] {CHANGE_LOG}")
    return 0


def run_delete(args, token: str) -> int:
    path = f"/calendars/primary/events/{urllib.parse.quote(args.delete, safe='')}"
    event = api("GET", path, token)
    if event.get("status") == "cancelled":
        raise SystemExit("[중단] 이미 삭제(취소)된 일정입니다.")
    if event.get("recurringEventId"):
        raise SystemExit("[중단] 반복 일정의 일부입니다. 반복 일정 삭제는 이 스크립트에서 하지 않습니다.")
    print("=" * 50)
    print("일정 삭제 미리보기 (기본 캘린더)")
    print("=" * 50)
    print_event(event)
    print("=" * 50)
    if not args.apply:
        print("[미리보기] 삭제하지 않았습니다. 사용자 승인 후 --apply 를 붙여 실행하세요.")
        return 0
    api("DELETE", path, token, {"sendUpdates": "none"})
    write_log("삭제", event, "성공")
    print("[성공] 일정을 삭제했습니다. (구글 캘린더 휴지통에서 일정 기간 복구 가능)")
    print(f"[기록] {CHANGE_LOG}")
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="NANA 구글 캘린더 조회·등록·수정·삭제 (변경은 --apply 때만)")
    ap.add_argument("--auth", action="store_true", help="구글 로그인")
    ap.add_argument("--reauth", action="store_true", help="--auth 와 함께: 기존 토큰을 백업하고 다시 로그인")
    ap.add_argument("--check", action="store_true", help="연결과 권한 확인만")
    ap.add_argument("--date", help="YYYY-MM-DD (기본: 오늘, Asia/Seoul) — 조회 시작일")
    ap.add_argument("--days", type=int, default=1, help="조회 일수 (기본 1)")
    ap.add_argument("--create", action="store_true", help="일정 등록 (기본: 미리보기)")
    ap.add_argument("--update", metavar="EVENT_ID", help="일정 수정 (기본: 미리보기)")
    ap.add_argument("--delete", metavar="EVENT_ID", help="일정 삭제 (기본: 미리보기)")
    ap.add_argument("--title", help="일정 제목")
    ap.add_argument("--start", help="시작: 'YYYY-MM-DD HH:MM' 또는 종일 'YYYY-MM-DD'")
    ap.add_argument("--end", help="종료: 'YYYY-MM-DD HH:MM' 또는 종일 'YYYY-MM-DD'(포함하지 않는 다음 날)")
    ap.add_argument("--location", help="장소")
    ap.add_argument("--attendees", help="참석자 이름 (텍스트만, 예: '가족' 또는 '홍길동, 김철수')")
    ap.add_argument("--description", help="설명")
    ap.add_argument("--reminders", help="알림(분 단위, 예: 1440,60) 또는 none. 생략 시 시각 일정 24시간·1시간 전, 종일 일정 없음")
    ap.add_argument("--repeat", help="등록 시 반복 규칙 (예: 'RRULE:FREQ=WEEKLY;BYDAY=WE', 끝 지정은 ;COUNT=8 또는 ;UNTIL=20270217)")
    ap.add_argument("--apply", action="store_true", help="등록·수정을 실제로 반영 (사용자 승인 후에만)")
    args = ap.parse_args()

    if args.auth:
        return run_auth(args.reauth)
    if sum(bool(x) for x in (args.create, args.update, args.delete)) > 1:
        ap.error("--create, --update, --delete 는 하나만 쓸 수 있습니다.")

    token = access_token()
    if args.create:
        return run_create(args, token)
    if args.update:
        return run_update(args, token)
    if args.delete:
        return run_delete(args, token)

    if args.check:
        cal = api("GET", "/calendars/primary", token)
        scope = load_env(TOKEN_ENV).get("GOOGLE_CALENDAR_SCOPE", "")
        print("[확인] 구글 캘린더 연결 성공")
        print(f"[확인] 허용된 권한: {describe_scope(scope)}")
        print(f"[확인] 기본 캘린더 시간대: {cal.get('timeZone', '확인 불가')}")
        return 0

    start = datetime.strptime(args.date, "%Y-%m-%d").replace(tzinfo=KST) if args.date \
        else datetime.now(KST).replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=max(args.days, 1))
    data = api("GET", "/calendars/primary/events", token, {
        "timeMin": start.isoformat(), "timeMax": end.isoformat(), "singleEvents": "true",
        "orderBy": "startTime", "timeZone": "Asia/Seoul", "maxResults": 250})
    items = [e for e in data.get("items", []) if e.get("status") != "cancelled"]

    last = (end - timedelta(days=1)).strftime("%Y-%m-%d")
    print("# 구글 캘린더 일정 조회 결과 (기본 캘린더)")
    print(f"- 조회 시각: {datetime.now(KST).strftime('%Y-%m-%d %H:%M')} (Asia/Seoul)")
    print(f"- 대상 기간: {start.strftime('%Y-%m-%d')} ~ {last}")
    print(f"- 일정 수: {len(items)}")
    for i, e in enumerate(items, 1):
        print(f"\n===== [{i}] =====")
        print_event(e)
    return 0


if __name__ == "__main__":
    sys.exit(main())
