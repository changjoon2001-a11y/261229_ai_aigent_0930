"""
네이버 메일 발송 스크립트 (NANA) — 사용자 승인 후 1통씩 발송

- Ai-Agent/config/email.env 에서 NAVER_EMAIL, NAVER_PASSWORD, NAVER_SMTP_SERVER, NAVER_SMTP_PORT 만 읽는다.
  값(계정 주소, 비밀번호, 서버 정보)은 화면, 로그, 기록 파일 어디에도 출력하지 않는다.
- 기본 실행은 **미리보기만** 한다. --send 를 붙여야 실제로 발송한다.
- 나나는 미리보기를 사용자에게 보여주고, 그 메일 1통에 대한 명시적인 승인을 받은 뒤에만 --send 로 실행한다.
  (일괄 승인 금지, 테스트 발송 금지 — skill_email.md 4.4)
- --save-draft 는 발송하지 않고 네이버 메일 '임시보관함'(IMAP \\Drafts 폴더)에 1통을 추가(APPEND)만 한다.
  받는 사람 없이도 저장할 수 있다. 기존 메일의 삭제, 이동, 읽음 표시 변경은 하지 않는다. (2026-12-22 사용자 요청)
- 삭제, 이동, 받은편지함 변경 기능은 없다. Python 표준 라이브러리만 사용한다.
- 발송·임시저장 결과(시각, 받는 사람, 참조, 제목, 첨부 이름, 결과)는 04_Email_Reply/send_log.md 에 남긴다. 본문은 남기지 않는다.

사용법:
    python send_mail.py --check
        # SMTP 로그인만 확인 (메일 발송 안 함)
    python send_mail.py --to a@example.com --subject "제목" --body-file body.txt
        # 미리보기만 (발송 안 함)
    python send_mail.py --to a@example.com --cc b@example.com --subject "Re: 제목" \
        --body-file body.txt --in-reply-to "<원본 Message-ID>" --attach file.pdf --send
        # 실제 발송
    python send_mail.py --subject "제목" --body-file body.txt --save-draft
        # 발송하지 않고 네이버 임시보관함에 저장 (받는 사람 생략 가능)
"""

import argparse
import imaplib
import mimetypes
import re
import smtplib
import ssl
import sys
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parents[3]          # Ai-Agent/
DEFAULT_ENV = ROOT / "config" / "email.env"
SEND_LOG = Path(__file__).resolve().parents[1] / "04_Email_Reply" / "send_log.md"
REQUIRED = ("NAVER_EMAIL", "NAVER_PASSWORD", "NAVER_SMTP_SERVER", "NAVER_SMTP_PORT")
ADDR_RE = re.compile(r"^[^@\s<>,;\"']+@[^@\s<>,;\"']+\.[^@\s<>,;\"']+$")
MAX_ATTACH_TOTAL = 10 * 1024 * 1024  # 첨부 합계 10MB 까지 (서버 제한 전에 안전하게 막음)


def load_env(path: Path) -> dict:
    """KEY=VALUE 형식의 env 파일을 읽는다. 값은 반환만 하고 출력하지 않는다."""
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def get_config(env_path: Path) -> dict:
    env = load_env(env_path)
    missing = [k for k in REQUIRED if not env.get(k)]
    if missing:
        raise SystemExit(f"[오류] email.env 에 값이 없는 항목: {', '.join(missing)}")
    try:
        port = int(env["NAVER_SMTP_PORT"])
    except ValueError:
        raise SystemExit("[오류] NAVER_SMTP_PORT 값이 숫자가 아닙니다.")
    return {"user": env["NAVER_EMAIL"], "password": env["NAVER_PASSWORD"],
            "server": env["NAVER_SMTP_SERVER"], "port": port,
            "imap_server": env.get("NAVER_IMAP_SERVER", "")}


def save_draft(cfg: dict, msg: EmailMessage) -> str:
    """네이버 IMAP 의 \\Drafts 폴더를 찾아 메일 1통을 추가한다. 다른 메일은 건드리지 않는다."""
    if not cfg["imap_server"]:
        raise SystemExit("[오류] email.env 에 값이 없는 항목: NAVER_IMAP_SERVER")
    conn = imaplib.IMAP4_SSL(cfg["imap_server"], 993, ssl_context=ssl.create_default_context(), timeout=30)
    try:
        conn.login(cfg["user"], cfg["password"])
        typ, data = conn.list()
        folder = None
        for line in data or []:
            text = line.decode("utf-8", "replace")
            if "\\Drafts" in text:
                folder = text.rsplit(' "/" ', 1)[-1].strip()
                break
        if not folder:
            raise RuntimeError("임시보관함(\\Drafts) 폴더를 찾지 못했습니다.")
        typ, resp = conn.append(folder, r"(\Draft \Seen)", imaplib.Time2Internaldate(datetime.now(KST)),
                                msg.as_bytes())
        if typ != "OK":
            raise RuntimeError(f"임시보관함 저장 실패: {resp!r}")
        return folder
    finally:
        try:
            conn.logout()
        except Exception:
            pass


def redact(text: str, cfg: dict) -> str:
    """오류 메시지 등에 계정 정보가 섞여 나오지 않도록 가린다."""
    for secret in (cfg["user"], cfg["password"], cfg["server"]):
        if secret:
            text = text.replace(secret, "***")
    return text


def connect(cfg: dict) -> smtplib.SMTP:
    ctx = ssl.create_default_context()
    if cfg["port"] == 465:
        conn = smtplib.SMTP_SSL(cfg["server"], cfg["port"], context=ctx, timeout=30)
    else:
        conn = smtplib.SMTP(cfg["server"], cfg["port"], timeout=30)
        conn.ehlo()
        conn.starttls(context=ctx)
        conn.ehlo()
    conn.login(cfg["user"], cfg["password"])
    return conn


def split_addrs(values) -> list:
    addrs = []
    for v in values or []:
        addrs += [a.strip() for a in re.split(r"[,;]", v) if a.strip()]
    bad = [a for a in addrs if not ADDR_RE.match(a)]
    if bad:
        raise SystemExit(f"[오류] 주소 형식이 올바르지 않습니다: {', '.join(bad)}")
    return addrs


def build_message(cfg: dict, args, body: str, attachments: list) -> EmailMessage:
    if "\n" in args.subject or "\r" in args.subject:
        raise SystemExit("[오류] 제목에 줄바꿈을 넣을 수 없습니다.")
    msg = EmailMessage()
    msg["From"] = cfg["user"]
    if args.to_list:
        msg["To"] = ", ".join(args.to_list)
    if args.cc_list:
        msg["Cc"] = ", ".join(args.cc_list)
    msg["Subject"] = args.subject
    msg["Date"] = formatdate(localtime=True)
    domain = cfg["user"].split("@", 1)[-1]
    msg["Message-ID"] = make_msgid(domain=domain)
    if args.in_reply_to:
        ref = args.in_reply_to.strip()
        if not (ref.startswith("<") and ref.endswith(">")) or "\n" in ref:
            raise SystemExit("[오류] --in-reply-to 는 <...> 형식의 Message-ID 여야 합니다.")
        msg["In-Reply-To"] = ref
        msg["References"] = ref
    msg.set_content(body, charset="utf-8")
    for path in attachments:
        ctype, _ = mimetypes.guess_type(path.name)
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(path.read_bytes(), maintype=maintype, subtype=subtype, filename=path.name)
    return msg


def print_preview(args, body: str, attachments: list) -> None:
    print("=" * 60)
    if args.save_draft:
        print("임시보관함 저장 미리보기 (발송하지 않음)")
    else:
        print("발송 미리보기 (이 내용 그대로 발송됩니다)")
    print("=" * 60)
    print("보내는 계정: 네이버 (주소는 표시하지 않음)")
    print(f"받는 사람: {', '.join(args.to_list) if args.to_list else '없음 (임시보관함에서 입력)'}")
    print(f"참조: {', '.join(args.cc_list) if args.cc_list else '없음'}")
    print(f"제목: {args.subject}")
    print(f"답장 연결: {args.in_reply_to or '없음 (새 메일)'}")
    if attachments:
        print("첨부: " + ", ".join(f"{p.name} ({p.stat().st_size:,} bytes)" for p in attachments))
    else:
        print("첨부: 없음")
    print("-" * 60)
    print(body)
    print("-" * 60)


def write_log(args, attachments: list, result: str, message_id: str = "") -> None:
    SEND_LOG.parent.mkdir(parents=True, exist_ok=True)
    new = not SEND_LOG.exists()
    with SEND_LOG.open("a", encoding="utf-8") as f:
        if new:
            f.write("# 메일 발송 기록\n\n"
                    "`scripts/send_mail.py --send` 실행 결과. 본문은 기록하지 않는다.\n\n"
                    "| 시각 | 받는 사람 | 참조 | 제목 | 첨부 | 결과 | Message-ID |\n"
                    "|---|---|---|---|---|---|---|\n")
        cell = lambda s: (s or "-").replace("|", "\\|").replace("\n", " ")
        f.write("| {} | {} | {} | {} | {} | {} | {} |\n".format(
            datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"),
            cell(", ".join(args.to_list)), cell(", ".join(args.cc_list)), cell(args.subject),
            cell(", ".join(p.name for p in attachments)), cell(result), cell(message_id)))


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="NANA 네이버 메일 발송 (기본: 미리보기만)")
    ap.add_argument("--env", type=Path, default=DEFAULT_ENV)
    ap.add_argument("--check", action="store_true", help="SMTP 로그인만 확인 (발송 안 함)")
    ap.add_argument("--to", action="append", help="받는 사람 (여러 명은 쉼표 또는 옵션 반복)")
    ap.add_argument("--cc", action="append", help="참조")
    ap.add_argument("--subject", help="제목")
    ap.add_argument("--body-file", type=Path, help="본문 텍스트 파일 (UTF-8)")
    ap.add_argument("--in-reply-to", help="답장할 원본 메일의 Message-ID (<...>)")
    ap.add_argument("--attach", action="append", type=Path, help="첨부 파일 경로 (옵션 반복)")
    ap.add_argument("--send", action="store_true", help="실제 발송 (사용자 승인 후에만)")
    ap.add_argument("--save-draft", action="store_true", help="발송하지 않고 네이버 임시보관함에 저장")
    args = ap.parse_args()
    if args.send and args.save_draft:
        ap.error("--send 와 --save-draft 는 함께 쓸 수 없습니다.")

    cfg = get_config(args.env)

    if args.check:
        try:
            conn = connect(cfg)
            conn.quit()
        except smtplib.SMTPAuthenticationError as e:
            print(f"[실패] 네이버 SMTP 로그인 실패 (코드 {e.smtp_code}). "
                  "네이버 메일 환경설정의 'POP3/SMTP 사용'과, 2단계 인증 사용 시 애플리케이션 비밀번호를 확인하세요.")
            return 1
        except Exception as e:
            print(f"[실패] SMTP 연결 오류: {type(e).__name__}: {redact(str(e), cfg)}")
            return 1
        print("[확인] 네이버 SMTP 로그인 성공 (메일은 발송하지 않음)")
        return 0

    if not (args.subject and args.body_file) or not (args.to or args.save_draft):
        ap.error("--to, --subject, --body-file 은 필수입니다. (--save-draft 는 --to 생략 가능, 로그인 확인만 하려면 --check)")
    args.to_list = split_addrs(args.to)
    args.cc_list = split_addrs(args.cc)
    if not args.body_file.is_file():
        raise SystemExit(f"[오류] 본문 파일이 없습니다: {args.body_file}")
    body = args.body_file.read_text(encoding="utf-8").strip() + "\n"
    attachments = [p.resolve() for p in (args.attach or [])]
    missing = [str(p) for p in attachments if not p.is_file()]
    if missing:
        raise SystemExit(f"[오류] 첨부 파일이 없습니다: {', '.join(missing)}")
    if sum(p.stat().st_size for p in attachments) > MAX_ATTACH_TOTAL:
        raise SystemExit("[오류] 첨부 파일 합계가 10MB를 넘습니다.")

    msg = build_message(cfg, args, body, attachments)
    print_preview(args, body, attachments)

    if args.save_draft:
        try:
            folder = save_draft(cfg, msg)
        except Exception as e:
            reason = f"{type(e).__name__}: {redact(str(e), cfg)}"
            write_log(args, attachments, f"임시보관함 저장 실패: {reason}")
            print(f"[실패] 임시보관함에 저장하지 못했습니다. {reason}")
            return 1
        write_log(args, attachments, f"임시보관함 저장 (발송 안 함, 폴더 {folder})", msg["Message-ID"])
        print(f"[성공] 네이버 임시보관함({folder})에 저장했습니다. 발송하지 않았습니다.")
        print(f"[기록] {SEND_LOG}")
        return 0

    if not args.send:
        print("[미리보기] 발송하지 않았습니다. 사용자 승인 후 --send 를 붙여 실행하세요.")
        return 0

    try:
        conn = connect(cfg)
        refused = conn.send_message(msg)
        conn.quit()
    except smtplib.SMTPAuthenticationError as e:
        write_log(args, attachments, f"실패: 로그인 오류(코드 {e.smtp_code})")
        print(f"[실패] 로그인 오류 (코드 {e.smtp_code}). 발송되지 않았습니다.")
        return 1
    except Exception as e:
        reason = f"{type(e).__name__}: {redact(str(e), cfg)}"
        write_log(args, attachments, f"실패: {reason}")
        print(f"[실패] 발송되지 않았습니다. {reason}")
        return 1

    if refused:
        result = "일부 실패: 거부된 주소 " + ", ".join(refused)
        print(f"[일부 실패] 다음 주소는 서버가 거부했습니다: {', '.join(refused)}")
    else:
        result = "성공"
        print("[성공] 메일을 발송했습니다.")
    write_log(args, attachments, result, msg["Message-ID"])
    print(f"[기록] {SEND_LOG}")
    return 0 if not refused else 1


if __name__ == "__main__":
    sys.exit(main())
