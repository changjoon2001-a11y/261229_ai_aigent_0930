"""
노션 캘린더('일정 관리' 데이터베이스) 조회·등록·수정·삭제 스크립트 (NANA)

- Ai-Agent/config/calender.env 에서 NOTION_TOKEN, NOTION_DATABASE_ID 를 읽는다. (값은 화면에 출력하지 않음)
- 데이터베이스 항목(속성)은 일정(제목), 날짜, 카테고리(선택), 완료(체크박스) 4개만 쓴다.
  항목을 새로 만들거나 바꾸지 않고, 카테고리 선택지도 추가하지 않는다. (skill_calendar.md 3.1, 10.2)
- 장소·참석자·내용·참고사항·구글 일정 ID 는 페이지 본문 줄로 적는다. ('장소: ...' 형식, skill_calendar.md 3.1·3.2)
- 등록·수정·삭제는 기본 실행이 **미리보기만** 하고, --apply 를 붙여야 실제로 반영한다.
  나나는 미리보기를 사용자에게 보여 주고 승인을 받은 뒤에만 --apply 로 실행한다.
- 삭제는 페이지를 휴지통으로 옮긴다(archived). 노션 휴지통에서 30일 동안 복구할 수 있다.
- 노션 API로는 알림을 설정할 수 없어 알림은 다루지 않는다. (알림은 구글 캘린더 쪽, skill_calendar.md 11장)
- 등록 미리보기에서 같은 날짜 일정과 같은 제목 일정을 보여 준다. (중복 검사 보조, 판단은 사용자 확인)
- 변경 결과는 05_Today_Schedule_Briefing/calendar_change_log.md 에 '[노션] 등록' 같은 작업명으로 남긴다. 본문은 기록하지 않는다.
- Python 표준 라이브러리만 사용한다.

사용법:
    python notion_calendar.py --check                     # 연결과 데이터베이스 항목 확인
    python notion_calendar.py                             # 오늘(Asia/Seoul) 일정
    python notion_calendar.py --date 2026-12-24 --days 7  # 기간 일정
    python notion_calendar.py --create --title "회의" --start "2026-12-24 14:00" --end "2026-12-24 15:00" \\
        --location "회의실 A" --attendees "영업팀" --description "안건" --note "자료 준비" --google-id <구글 일정 ID>
        # 등록 미리보기 (종일 일정은 --start 2026-12-24, 여러 날은 --end 2026-12-26 처럼 마지막 날 포함)
        # 실제 등록은 --apply 추가
    python notion_calendar.py --update <페이지 ID> --start "2026-12-24 15:00"   # 바꿀 항목만. 빈 값("")은 그 줄 삭제
    python notion_calendar.py --delete <페이지 ID>        # 휴지통 이동 미리보기. 실제 이동은 --apply 추가
"""

import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
CONFIG = Path(__file__).resolve().parents[3] / "config"
ENV_FILE = CONFIG / "calender.env"
CHANGE_LOG = Path(__file__).resolve().parents[1] / "05_Today_Schedule_Briefing" / "calendar_change_log.md"
API = "https://api.notion.com/v1"
NOTION_VERSION = "2022-06-28"

P_TITLE, P_DATE, P_CATEGORY, P_DONE = "일정", "날짜", "카테고리", "완료"
# 본문 줄 (순서대로 적는다)
BODY_FIELDS = [("location", "장소"), ("attendees", "참석자"), ("description", "내용"),
               ("note", "참고사항"), ("google_id", "구글 일정 ID")]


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


ENV = {}


def config() -> dict:
    if not ENV:
        env = load_env(ENV_FILE)
        missing = [k for k in ("NOTION_TOKEN", "NOTION_DATABASE_ID") if not env.get(k)]
        if missing:
            raise SystemExit(f"[오류] calender.env 에 값이 없는 항목: {', '.join(missing)}")
        ENV.update(env)
    return ENV


def api(method: str, path: str, body: dict = None) -> dict:
    headers = {"Authorization": f"Bearer {config()['NOTION_TOKEN']}", "Notion-Version": NOTION_VERSION}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(f"{API}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        try:
            b = json.loads(e.read().decode() or "{}")
        except Exception:
            b = {}
        raise SystemExit(f"[실패] 노션 API 응답 {e.code}: {b.get('code', '')} {b.get('message', '')}")
    except urllib.error.URLError as e:
        raise SystemExit(f"[실패] 노션 연결 오류: {e.reason}")


# ---------- 읽기 ----------

def rich(text: str) -> list:
    return [{"type": "text", "text": {"content": text[i:i + 2000]}} for i in range(0, len(text), 2000)] or []


def plain(rt: list) -> str:
    return "".join(x.get("plain_text", "") for x in rt or [])


def database() -> dict:
    db = api("GET", f"/databases/{config()['NOTION_DATABASE_ID']}")
    props = db.get("properties", {})
    expected = {P_TITLE: "title", P_DATE: "date", P_CATEGORY: "select", P_DONE: "checkbox"}
    wrong = [f"{k}({v})" for k, v in expected.items() if props.get(k, {}).get("type") != v]
    if wrong:
        raise SystemExit(f"[중단] 데이터베이스 항목이 예상과 다릅니다: {', '.join(wrong)} — 항목은 고치지 않습니다. 사용자 확인 필요.")
    return db


def categories(db: dict) -> list:
    return [o["name"] for o in db["properties"][P_CATEGORY]["select"].get("options", [])]


def body_blocks(page_id: str) -> list:
    blocks, cursor = [], None
    while True:
        q = f"?page_size=100" + (f"&start_cursor={cursor}" if cursor else "")
        r = api("GET", f"/blocks/{page_id}/children{q}")
        blocks += r.get("results", [])
        if not r.get("has_more"):
            return blocks
        cursor = r.get("next_cursor")


def body_fields(blocks: list) -> dict:
    """본문 단락 중 '장소: ...' 같은 줄 → {field: (값, block_id)}"""
    found = {}
    for b in blocks:
        if b.get("type") != "paragraph":
            continue
        text = plain(b["paragraph"].get("rich_text"))
        for key, label in BODY_FIELDS:
            if text.startswith(f"{label}:") and key not in found:
                found[key] = (text[len(label) + 1:].strip(), b["id"])
    return found


def parse_notion_date(v: str):
    if not v:
        return None
    if "T" in v:
        return datetime.fromisoformat(v.replace("Z", "+00:00")).astimezone(KST)
    return date.fromisoformat(v)


def fmt_when(d: dict) -> str:
    if not d:
        return "(날짜 없음)"
    s, e = parse_notion_date(d.get("start")), parse_notion_date(d.get("end"))
    f = lambda x: x.strftime("%Y-%m-%d %H:%M") if isinstance(x, datetime) else f"{x.isoformat()} 종일"
    return f(s) + (f" ~ {f(e)}" if e else "")


def page_view(page: dict, fields: dict = None) -> dict:
    pr = page.get("properties", {})
    v = {"id": page.get("id", "?"), "title": plain(pr.get(P_TITLE, {}).get("title")),
         "date": pr.get(P_DATE, {}).get("date"),
         "category": (pr.get(P_CATEGORY, {}).get("select") or {}).get("name", ""),
         "done": pr.get(P_DONE, {}).get("checkbox", False)}
    for key, _ in BODY_FIELDS:
        v[key] = (fields or {}).get(key, ("", None))[0]
    return v


def print_view(v: dict) -> None:
    print(f"ID: {v['id']}")
    print(f"시간: {fmt_when(v['date'])}")
    print(f"제목: {v['title'] or '(제목 없음)'}")
    print(f"카테고리: {v['category'] or '-'} | 완료: {'예' if v['done'] else '아니오'}")
    for key, label in BODY_FIELDS:
        if v.get(key):
            text = " ".join(v[key].split())
            print(f"{label}: {text[:300]}{' …(이하 생략)' if len(text) > 300 else ''}")
    print("알림: 없음 (노션 API 미지원 — 알림은 구글 캘린더)")


def query_range(start: date, days: int) -> list:
    """시작일부터 days 일 동안 (Asia/Seoul 날짜 기준) 일정. 시간대 차이를 피하려고 넓게 가져와 걸러 낸다."""
    end = start + timedelta(days=max(days, 1))
    flt = {"and": [{"property": P_DATE, "date": {"on_or_after": (start - timedelta(days=1)).isoformat()}},
                   {"property": P_DATE, "date": {"before": (end + timedelta(days=1)).isoformat()}}]}
    pages, cursor = [], None
    while True:
        body = {"page_size": 100, "filter": flt, "sorts": [{"property": P_DATE, "direction": "ascending"}]}
        if cursor:
            body["start_cursor"] = cursor
        r = api("POST", f"/databases/{config()['NOTION_DATABASE_ID']}/query", body)
        pages += r.get("results", [])
        if not r.get("has_more"):
            break
        cursor = r.get("next_cursor")

    def in_range(p):
        d = (p["properties"].get(P_DATE) or {}).get("date") or {}
        s = parse_notion_date(d.get("start"))
        e = parse_notion_date(d.get("end")) or s
        if s is None:
            return False
        sd = s.date() if isinstance(s, datetime) else s
        ed = e.date() if isinstance(e, datetime) else e
        return sd < end and ed >= start
    return [p for p in pages if in_range(p) and not p.get("archived")]


# ---------- 쓰기 ----------

def parse_when(text: str) -> str:
    """'YYYY-MM-DD HH:MM' → 시각, 'YYYY-MM-DD' → 종일."""
    text = text.strip()
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=KST).isoformat()
    except ValueError:
        pass
    try:
        return datetime.strptime(text, "%Y-%m-%d").date().isoformat()
    except ValueError:
        raise SystemExit(f"[오류] 시간 형식이 올바르지 않습니다: '{text}' (예: 2026-12-24 14:00 또는 2026-12-24)")


def date_prop(start: str, end: str = None) -> dict:
    if end:
        if ("T" in start) != ("T" in end):
            raise SystemExit("[오류] 시작과 종료는 둘 다 시각이거나 둘 다 날짜(종일)여야 합니다.")
        if parse_notion_date(end) < parse_notion_date(start):
            raise SystemExit("[오류] 종료가 시작보다 빠를 수 없습니다.")
    return {"start": start, "end": end or None}


def check_category(db: dict, name: str) -> None:
    if name and name not in categories(db):
        raise SystemExit(f"[중단] '{name}'은(는) 카테고리 선택지에 없습니다. 선택지는 추가하지 않습니다. "
                         f"(있는 선택지: {', '.join(categories(db))})")


def paragraph(text: str) -> dict:
    return {"object": "block", "type": "paragraph", "paragraph": {"rich_text": rich(text)}}


def write_log(action: str, v: dict, result: str) -> None:
    CHANGE_LOG.parent.mkdir(parents=True, exist_ok=True)
    new = not CHANGE_LOG.exists()
    cell = lambda s: (s or "-").replace("|", "\\|").replace("\n", " ")
    with CHANGE_LOG.open("a", encoding="utf-8") as f:
        if new:
            f.write("# 캘린더 변경 기록\n\n설명·본문은 기록하지 않는다.\n\n"
                    "| 시각 | 작업 | 일정 시간 | 제목 | 결과 | 일정 ID |\n|---|---|---|---|---|---|\n")
        f.write("| {} | {} | {} | {} | {} | {} |\n".format(
            datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"), f"[노션] {action}",
            cell(fmt_when(v.get("date"))), cell(v.get("title")), cell(result), cell(v.get("id"))))


def show_same_day(start: str, title: str, exclude: str = None) -> None:
    d = parse_notion_date(start)
    day = d.date() if isinstance(d, datetime) else d
    others = [page_view(p) for p in query_range(day, 1) if p["id"] != exclude]
    same = [o for o in others if o["title"] == title]
    print(f"[중복 검사] {day.isoformat()} 노션 일정 {len(others)}건" + (":" if others else ""))
    for o in others:
        print(f"  - {fmt_when(o['date'])} | {o['title']}")
    if same:
        print(f"[주의] 같은 날짜에 같은 제목 일정이 {len(same)}건 있습니다. 중복인지 사용자 확인 필요.")


def run_create(args) -> int:
    if not (args.title and args.start):
        raise SystemExit("[오류] 등록에는 --title 과 --start 가 필요합니다.")
    db = database()
    check_category(db, args.category)
    d = date_prop(parse_when(args.start), parse_when(args.end) if args.end else None)
    props = {P_TITLE: {"title": rich(args.title)}, P_DATE: {"date": d}}
    if args.category:
        props[P_CATEGORY] = {"select": {"name": args.category}}
    lines = [(label, (getattr(args, key) or "").strip()) for key, label in BODY_FIELDS]
    lines = [(l, t) for l, t in lines if t]
    view = {"id": "(등록 후 생성)", "title": args.title, "date": d, "category": args.category or "", "done": False}
    view |= {key: (getattr(args, key) or "").strip() for key, _ in BODY_FIELDS}
    print("=" * 50)
    print("노션 일정 등록 미리보기 ('일정 관리')")
    print("=" * 50)
    print_view(view)
    print("-" * 50)
    show_same_day(d["start"], args.title)
    print("=" * 50)
    if not args.apply:
        print("[미리보기] 등록하지 않았습니다. 사용자 승인 후 --apply 를 붙여 실행하세요.")
        return 0
    page = api("POST", "/pages", {"parent": {"database_id": config()["NOTION_DATABASE_ID"]}, "properties": props,
                                  "children": [paragraph(f"{l}: {t}") for l, t in lines]})
    saved = page_view(page, body_fields(body_blocks(page["id"])))
    write_log("등록", saved, "성공")
    print(f"[성공] 노션 일정을 등록했습니다. ID: {page['id']}")
    print(f"[확인] 저장된 내용 — 시간: {fmt_when(saved['date'])} | 제목: {saved['title']} | 본문 줄 {len(lines)}개")
    print(f"[기록] {CHANGE_LOG}")
    return 0


def get_page(page_id: str) -> dict:
    page = api("GET", f"/pages/{page_id}")
    if page.get("archived") or page.get("in_trash"):
        raise SystemExit("[중단] 이미 휴지통에 있는 페이지입니다.")
    if page.get("parent", {}).get("database_id", "").replace("-", "") != config()["NOTION_DATABASE_ID"].replace("-", ""):
        raise SystemExit("[중단] '일정 관리' 데이터베이스의 페이지가 아닙니다. 다른 페이지는 다루지 않습니다.")
    return page


def run_update(args) -> int:
    db = database()
    page = get_page(args.update)
    blocks = body_blocks(page["id"])
    fields = body_fields(blocks)
    before = page_view(page, fields)
    props = {}
    if args.title:
        props[P_TITLE] = {"title": rich(args.title)}
    if args.start or args.end is not None:
        old = before["date"] or {}
        start = parse_when(args.start) if args.start else old.get("start")
        if not start:
            raise SystemExit("[오류] 기존 날짜가 없어 --start 가 필요합니다.")
        if args.end is not None:
            end = parse_when(args.end) if args.end else None
        elif args.start and old.get("end"):
            raise SystemExit("[오류] 기존 일정에 종료가 있습니다. 시작을 바꿀 때는 --end 도 지정하세요. (빈 값 \"\"이면 종료 없음)")
        else:
            end = old.get("end")
        props[P_DATE] = {"date": date_prop(start, end)}
    if args.category is not None:
        check_category(db, args.category)
        props[P_CATEGORY] = {"select": {"name": args.category} if args.category else None}
    if args.done is not None:
        props[P_DONE] = {"checkbox": args.done == "yes"}
    line_changes = [(key, label, getattr(args, key).strip()) for key, label in BODY_FIELDS if getattr(args, key) is not None]
    if not props and not line_changes:
        raise SystemExit("[오류] 바꿀 항목을 지정하세요. (--title, --start, --end, --category, --done, --location, "
                         "--attendees, --description, --note, --google-id)")
    after = dict(before)
    if args.title:
        after["title"] = args.title
    if P_DATE in props:
        after["date"] = props[P_DATE]["date"]
    if args.category is not None:
        after["category"] = args.category
    if args.done is not None:
        after["done"] = args.done == "yes"
    for key, _, text in line_changes:
        after[key] = text
    print("=" * 50)
    print("노션 일정 수정 미리보기 ('일정 관리')")
    print("=" * 50)
    print("[수정 전]")
    print_view(before)
    print("-" * 50)
    print("[수정 후]")
    print_view(after)
    if P_DATE in props or args.title:
        print("-" * 50)
        show_same_day(after["date"]["start"], after["title"], exclude=page["id"])
    print("=" * 50)
    if not args.apply:
        print("[미리보기] 수정하지 않았습니다. 사용자 승인 후 --apply 를 붙여 실행하세요.")
        return 0
    if props:
        api("PATCH", f"/pages/{page['id']}", {"properties": props})
    new_blocks = []
    for key, label, text in line_changes:
        old = fields.get(key)
        if old and text:
            api("PATCH", f"/blocks/{old[1]}", {"paragraph": {"rich_text": rich(f"{label}: {text}")}})
        elif old and not text:
            api("DELETE", f"/blocks/{old[1]}")  # 본문 줄 하나만 지움 (페이지는 그대로)
        elif text:
            new_blocks.append(paragraph(f"{label}: {text}"))
    if new_blocks:
        api("PATCH", f"/blocks/{page['id']}/children", {"children": new_blocks})
    saved = page_view(api("GET", f"/pages/{page['id']}"), body_fields(body_blocks(page["id"])))
    write_log("수정", saved, "성공")
    print("[성공] 노션 일정을 수정했습니다.")
    print(f"[확인] 저장된 내용 — 시간: {fmt_when(saved['date'])} | 제목: {saved['title']}")
    print(f"[기록] {CHANGE_LOG}")
    return 0


def run_delete(args) -> int:
    database()
    page = get_page(args.delete)
    v = page_view(page, body_fields(body_blocks(page["id"])))
    print("=" * 50)
    print("노션 일정 삭제(휴지통 이동) 미리보기 ('일정 관리')")
    print("=" * 50)
    print_view(v)
    print("=" * 50)
    if not args.apply:
        print("[미리보기] 삭제하지 않았습니다. 사용자 승인 후 --apply 를 붙여 실행하세요.")
        return 0
    r = api("PATCH", f"/pages/{page['id']}", {"archived": True})
    if not (r.get("archived") or r.get("in_trash")):
        raise SystemExit("[실패] 휴지통 이동이 응답으로 확인되지 않았습니다.")
    write_log("삭제", v, "성공 (휴지통)")
    print("[성공] 노션 일정을 휴지통으로 옮겼습니다. (30일 동안 복구 가능)")
    print(f"[기록] {CHANGE_LOG}")
    return 0


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="NANA 노션 캘린더('일정 관리') 조회·등록·수정·삭제 (변경은 --apply 때만)")
    ap.add_argument("--check", action="store_true", help="연결과 데이터베이스 항목 확인만")
    ap.add_argument("--date", help="YYYY-MM-DD (기본: 오늘, Asia/Seoul) — 조회 시작일")
    ap.add_argument("--days", type=int, default=1, help="조회 일수 (기본 1)")
    ap.add_argument("--create", action="store_true", help="일정 등록 (기본: 미리보기)")
    ap.add_argument("--update", metavar="PAGE_ID", help="일정 수정 (기본: 미리보기)")
    ap.add_argument("--delete", metavar="PAGE_ID", help="일정 휴지통 이동 (기본: 미리보기)")
    ap.add_argument("--title", help="일정 제목")
    ap.add_argument("--start", help="시작: 'YYYY-MM-DD HH:MM' 또는 종일 'YYYY-MM-DD'")
    ap.add_argument("--end", help="종료: 'YYYY-MM-DD HH:MM' 또는 종일 'YYYY-MM-DD'(마지막 날 포함). 수정 시 \"\"는 종료 없음")
    ap.add_argument("--category", help="카테고리 (기존 선택지만). 수정 시 \"\"는 비움")
    ap.add_argument("--done", choices=["yes", "no"], help="완료 체크 (수정 시)")
    ap.add_argument("--location", help="장소 (본문 줄)")
    ap.add_argument("--attendees", help="참석자 이름 텍스트 (본문 줄)")
    ap.add_argument("--description", help="내용 (본문 줄)")
    ap.add_argument("--note", help="참고사항 (본문 줄)")
    ap.add_argument("--google-id", dest="google_id", help="연결된 구글 캘린더 일정 ID (본문 줄)")
    ap.add_argument("--apply", action="store_true", help="실제로 반영 (사용자 승인 후에만)")
    args = ap.parse_args()

    if sum(bool(x) for x in (args.create, args.update, args.delete)) > 1:
        ap.error("--create, --update, --delete 는 하나만 쓸 수 있습니다.")
    if args.create:
        return run_create(args)
    if args.update:
        return run_update(args)
    if args.delete:
        return run_delete(args)

    if args.check:
        db = database()
        print("[확인] 노션 연결 성공")
        print(f"[확인] 데이터베이스: {plain(db.get('title'))}")
        print(f"[확인] 항목: {P_TITLE}(제목), {P_DATE}(날짜), {P_CATEGORY}(선택), {P_DONE}(체크박스) — 예상과 일치")
        print(f"[확인] 카테고리 선택지: {', '.join(categories(db))}")
        return 0

    start = datetime.strptime(args.date, "%Y-%m-%d").date() if args.date else datetime.now(KST).date()
    pages = query_range(start, args.days)
    last = start + timedelta(days=max(args.days, 1) - 1)
    print("# 노션 캘린더 일정 조회 결과 ('일정 관리')")
    print(f"- 조회 시각: {datetime.now(KST).strftime('%Y-%m-%d %H:%M')} (Asia/Seoul)")
    print(f"- 대상 기간: {start.isoformat()} ~ {last.isoformat()}")
    print(f"- 일정 수: {len(pages)}")
    for i, p in enumerate(pages, 1):
        print(f"\n===== [{i}] =====")
        print_view(page_view(p, body_fields(body_blocks(p["id"]))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
