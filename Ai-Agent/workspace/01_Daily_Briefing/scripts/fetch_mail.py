"""
메일 읽기 전용 수집 스크립트 (NANA) — 네이버, 구글(Gmail)

- Ai-Agent/config/email.env 에서 선택한 계정의 값만 읽는다. 값은 절대 출력하지 않는다.
- 받은편지함을 읽기 전용(EXAMINE)으로 열고 BODY.PEEK 로 가져오므로 '읽음' 표시가 생기지 않는다.
- 삭제, 이동, 플래그 변경, 발송 기능은 없다. 첨부파일은 열지 않고 이름만 표시한다.
- Python 표준 라이브러리만 사용한다.

사용법 (--account 생략 시 naver):
    python fetch_mail.py --check                     # 로그인 + 받은편지함 열기만 확인
    python fetch_mail.py                             # 오늘(Asia/Seoul) 받은 메일 출력
    python fetch_mail.py --date 2026-12-17           # 특정 날짜 메일 출력
    python fetch_mail.py --days 7                    # 오늘 포함 최근 7일 메일 출력
    python fetch_mail.py --account google --days 7   # Gmail 최근 7일
"""

import argparse
import html
import imaplib
import re
import ssl
import sys
from datetime import datetime, timedelta, timezone
from email import message_from_bytes, policy
from email.utils import parsedate_to_datetime
from pathlib import Path

KST = timezone(timedelta(hours=9))  # 한국은 서머타임이 없어 고정 오프셋으로 충분
IMAP_PORT = 993
DEFAULT_ENV = Path(__file__).resolve().parents[3] / "config" / "email.env"

# 계정별 env 키. server_default 는 env 에 서버 항목이 없을 때 쓰는 기본값.
ACCOUNTS = {
    "naver": {"label": "네이버", "prefix": "NAVER", "server_default": None},
    "google": {"label": "구글(Gmail)", "prefix": "GOOGLE", "server_default": "imap.gmail.com"},
}


def load_env(path: Path) -> dict:
    """KEY="VALUE" 형식의 env 파일을 읽는다. 값은 반환만 하고 출력하지 않는다."""
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    return html.unescape(raw)


def extract_body(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        content = part.get_content()
    except Exception:  # 인코딩이 깨진 메일
        payload = part.get_payload(decode=True) or b""
        content = payload.decode("utf-8", errors="replace")
    if part.get_content_type() == "text/html":
        content = html_to_text(content)
    content = re.sub(r"[ \t\r\f\v]+", " ", content)
    content = re.sub(r"\n\s*\n+", "\n", content)
    return content.strip()


def attachment_names(msg) -> list:
    names = []
    for part in msg.iter_attachments():
        names.append(part.get_filename() or "(이름 없음)")
    return names


def connect(env: dict, account: str) -> imaplib.IMAP4_SSL:
    cfg = ACCOUNTS[account]
    p = cfg["prefix"]
    server = env.get(f"{p}_IMAP_SERVER") or cfg["server_default"]
    missing = [k for k in (f"{p}_EMAIL", f"{p}_PASSWORD") if not env.get(k)]
    if not server:
        missing.append(f"{p}_IMAP_SERVER")
    if missing:
        raise SystemExit(f"[오류] email.env 에 값이 없는 항목: {', '.join(missing)}")
    conn = imaplib.IMAP4_SSL(server, IMAP_PORT,
                             ssl_context=ssl.create_default_context(), timeout=30)
    conn.login(env[f"{p}_EMAIL"], env[f"{p}_PASSWORD"])
    status, data = conn.select("INBOX", readonly=True)  # EXAMINE: 읽기 전용
    if status != "OK":
        raise SystemExit("[오류] 받은편지함을 열 수 없습니다.")
    return conn


def fetch_range(conn, start, end, max_body: int) -> list:
    """start ~ end (Asia/Seoul 날짜, 양끝 포함) 사이에 받은 메일을 가져온다."""
    # IMAP SINCE 는 날짜 단위(서버 기준)라 하루 앞부터 넓게 찾고, Date 헤더로 다시 거른다.
    since = (start - timedelta(days=1)).strftime("%d-%b-%Y")
    status, data = conn.uid("SEARCH", None, "SINCE", since)
    if status != "OK":
        raise SystemExit("[오류] 메일 검색에 실패했습니다.")
    uids = data[0].split()
    mails = []
    for uid in uids:
        status, parts = conn.uid("FETCH", uid, "(BODY.PEEK[])")  # PEEK: 읽음 표시 안 함
        if status != "OK" or not parts or not isinstance(parts[0], tuple):
            mails.append({"uid": uid.decode(), "error": "가져오기 실패"})
            continue
        msg = message_from_bytes(parts[0][1], policy=policy.default)
        try:
            sent = parsedate_to_datetime(str(msg["Date"])).astimezone(KST)
        except Exception:
            sent = None
        if sent is None or not (start <= sent.date() <= end):
            continue
        body = extract_body(msg)
        mails.append({
            "uid": uid.decode(),
            "message_id": str(msg.get("Message-ID", "")).strip(),
            "date": sent.strftime("%Y-%m-%d %H:%M"),
            "from": str(msg.get("From", "")),
            "subject": str(msg.get("Subject", "")),
            "attachments": attachment_names(msg),
            "body": body[:max_body] + (" …(이하 생략)" if len(body) > max_body else ""),
        })
    mails.sort(key=lambda m: m.get("date", ""))
    return mails


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="메일 읽기 전용 수집 (네이버, 구글)")
    ap.add_argument("--account", choices=sorted(ACCOUNTS), default="naver", help="메일 계정 (기본 naver)")
    ap.add_argument("--env", type=Path, default=DEFAULT_ENV)
    ap.add_argument("--check", action="store_true", help="로그인과 받은편지함 열기만 확인")
    ap.add_argument("--date", help="YYYY-MM-DD (기본: 오늘, Asia/Seoul) — 조회 기간의 마지막 날")
    ap.add_argument("--days", type=int, default=1, help="--date 부터 거슬러 올라가 조회할 일수 (기본 1)")
    ap.add_argument("--max-body", type=int, default=1500, help="메일당 본문 최대 글자 수")
    args = ap.parse_args()

    if not args.env.exists():
        print(f"[오류] env 파일이 없습니다: {args.env}")
        return 1
    env = load_env(args.env)
    now = datetime.now(KST)
    day = datetime.strptime(args.date, "%Y-%m-%d").date() if args.date else now.date()
    start = day - timedelta(days=max(args.days, 1) - 1)

    label = ACCOUNTS[args.account]["label"]
    try:
        conn = connect(env, args.account)
    except imaplib.IMAP4.error as e:
        print(f"[오류] {label} 로그인 실패: {e}")
        print(f"  - {label} IMAP 사용 설정, 앱 비밀번호(2단계 인증 사용 시)를 확인하세요.")
        return 2
    except (OSError, ssl.SSLError) as e:
        print(f"[오류] 서버 연결 실패: {type(e).__name__}: {e}")
        return 3

    try:
        if args.check:
            status, data = conn.status("INBOX", "(MESSAGES UNSEEN)")
            print(f"[확인] {label} 로그인 성공, 받은편지함 읽기 전용으로 열림")
            if status == "OK":
                print(f"[확인] 받은편지함 상태: {data[0].decode(errors='replace')}")
            return 0

        mails = fetch_range(conn, start, day, args.max_body)
        print(f"# {label} 메일 수집 결과")
        print(f"- 조회 시각: {now.strftime('%Y-%m-%d %H:%M')} (Asia/Seoul)")
        print(f"- 대상 기간: {start.isoformat()} ~ {day.isoformat()}")
        print(f"- 메일 수: {len(mails)}")
        for i, m in enumerate(mails, 1):
            print(f"\n===== [{i}] =====")
            if "error" in m:
                print(f"UID: {m['uid']} / 오류: {m['error']}")
                continue
            print(f"Message-ID: {m['message_id']}")
            print(f"날짜: {m['date']}")
            print(f"보낸사람: {m['from']}")
            print(f"제목: {m['subject']}")
            print(f"첨부: {', '.join(m['attachments']) if m['attachments'] else '없음'}")
            print("본문:")
            print(m["body"] or "(본문 없음)")
        return 0
    finally:
        try:
            conn.logout()
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())
