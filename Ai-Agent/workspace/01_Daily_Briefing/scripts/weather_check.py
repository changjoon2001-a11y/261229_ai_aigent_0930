"""
날씨 기반 데일리 브리핑 스크립트 (NANA) — skill/weather_check.md 기준

- API 키: Ai-Agent/config/weather.env 의 OPENWEATHER_API_KEY (값과 키가 들어간 주소는 출력하지 않음)
- 사용 API (OpenWeather 무료 범위):
    현재 날씨      /data/2.5/weather
    예보          /data/2.5/forecast            (5일, 3시간 간격)
    대기질        /data/2.5/air_pollution, /data/2.5/air_pollution/forecast  (PM10, PM2.5, AQI)
    장소 좌표      /geo/1.0/direct                (일정 장소 → 위도·경도)
- 기상특보: 다루지 않는다 (2026-12-24 사용자 결정). 위험도는 양호·주의·경고 3단계만 쓴다.
- 일정: 구글 캘린더(fetch_calendar.py)와 노션 캘린더(notion_calendar.py)에서 해당 날짜 일정을 읽기만 한다.
  노션 본문의 '구글 일정 ID'로 두 캘린더의 같은 일정은 1건으로 묶는다. 일정을 바꾸지 않는다.
- 캐시: 01_Daily_Briefing/data/weather_cache.json (키 값은 저장하지 않음)
- --write-briefing: 01_Daily_Briefing/daily_briefing.md 의 날씨 섹션(<!-- WEATHER:START --> ~ <!-- WEATHER:END -->)만 갱신한다.
  파일이 없으면 날씨 섹션만 있는 파일을 새로 만든다. 다른 내용은 건드리지 않는다.
- Python 표준 라이브러리만 사용한다.

사용법:
    python weather_check.py --check                 # 키·현재 날씨·예보·대기질 연결 확인
    python weather_check.py                         # 오늘 날씨 브리핑 출력 (일정 포함)
    python weather_check.py --date 2026-12-28       # 특정 날짜 (예보 범위 5일 안)
    python weather_check.py --no-calendar           # 일정 없이 날씨만
    python weather_check.py --write-briefing        # daily_briefing.md 날씨 섹션 갱신
    python weather_check.py --no-cache              # 캐시 무시하고 새로 조회
"""

import argparse
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
HERE = Path(__file__).resolve().parent
BASE = HERE.parent
ENV_FILE = BASE.parents[1] / "config" / "weather.env"
CACHE_FILE = BASE / "data" / "weather_cache.json"
BRIEFING_FILE = BASE / "daily_briefing.md"
MARK_START, MARK_END = "<!-- WEATHER:START -->", "<!-- WEATHER:END -->"
API = "https://api.openweathermap.org"
SEOUL = {"name": "서울", "lat": 37.5665, "lon": 126.9780}
TTL = {"weather": 600, "forecast": 1800, "air": 1800, "air_fc": 3600, "geo": 30 * 86400}
STATS = {"api": 0, "cache": 0}

SLOTS = [("새벽", 0, 6), ("오전", 6, 12), ("오후", 12, 18), ("저녁", 18, 24)]


# ---------- 공통 ----------

def api_key() -> str:
    if not ENV_FILE.exists():
        raise SystemExit("[오류] config/weather.env 가 없습니다. OPENWEATHER_API_KEY 설정이 필요합니다.")
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("OPENWEATHER_API_KEY") and "=" in line:
            v = line.split("=", 1)[1].strip().strip('"').strip("'")
            if v:
                return v
    raise SystemExit("[오류] weather.env 에 OPENWEATHER_API_KEY 값이 없습니다. 설정이 필요합니다.")


def load_cache() -> dict:
    try:
        return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


CACHE = {}
USE_CACHE = True


def save_cache() -> None:
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(json.dumps(CACHE, ensure_ascii=False), encoding="utf-8")


def call(kind: str, path: str, params: dict):
    """OpenWeather 호출 (캐시, 재시도 2회, 429는 30초 대기 후 1회 재시도). 키는 출력하지 않는다."""
    ck = f"{kind}|{path}|" + "|".join(f"{k}={params[k]}" for k in sorted(params))
    hit = CACHE.get(ck)
    if USE_CACHE and hit and time.time() - hit["t"] < TTL[kind]:
        STATS["cache"] += 1
        return hit["data"], hit["t"]
    q = urllib.parse.urlencode(params | {"appid": api_key()})
    waited = False
    for attempt in range(3):
        try:
            with urllib.request.urlopen(f"{API}{path}?{q}", timeout=20) as r:
                data = json.load(r)
            STATS["api"] += 1
            now = time.time()
            CACHE[ck] = {"t": now, "data": data}
            return data, now
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise RuntimeError("API 키 인증 실패(401) — weather.env 의 키 확인 필요")
            if e.code == 429 and not waited:
                waited = True
                time.sleep(30)
                continue
            raise RuntimeError(f"OpenWeather 응답 {e.code}")
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == 2:
                raise RuntimeError(f"네트워크 오류: {getattr(e, 'reason', e)}")
            time.sleep(2)
    raise RuntimeError("조회 실패")


def deg(t) -> str:
    v = round(t)
    return str(0 if v == 0 else v)


def rng(a, b) -> str:
    return f"{deg(a)}°C" if deg(a) == deg(b) else f"{deg(a)}~{deg(b)}°C"


def at(ts) -> datetime:
    return datetime.fromtimestamp(ts, KST)


def hm(ts) -> str:
    return at(ts).strftime("%Y-%m-%d %H:%M")


# ---------- 조회 ----------

def get_weather(loc):
    return call("weather", "/data/2.5/weather", {"lat": loc["lat"], "lon": loc["lon"], "units": "metric", "lang": "kr"})


def get_forecast(loc):
    return call("forecast", "/data/2.5/forecast", {"lat": loc["lat"], "lon": loc["lon"], "units": "metric", "lang": "kr"})


def get_air(loc):
    return call("air", "/data/2.5/air_pollution", {"lat": loc["lat"], "lon": loc["lon"]})


def get_air_fc(loc):
    return call("air_fc", "/data/2.5/air_pollution/forecast", {"lat": loc["lat"], "lon": loc["lon"]})


def dist_km(a, b) -> float:
    r = 6371
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dp, dl = p2 - p1, math.radians(b["lon"] - a["lon"])
    return 2 * r * math.asin(math.sqrt(math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2))


ONLINE_WORDS = ("온라인", "google meet", "zoom", "줌", "화상", "teams", "webex")
GENERIC_WORDS = ("인근", "근처", "부근", "일대", "주변")
PROVINCES = ("경기", "경기도", "강원", "강원도", "충북", "충남", "충청북도", "충청남도", "전북", "전남", "전라북도", "전라남도",
             "경북", "경남", "경상북도", "경상남도", "제주도")


def geocode(text: str):
    """일정 장소 → {'name','lat','lon','note'}. 지역을 찾지 못하면 None (추측하지 않음)."""
    text = (text or "").strip()
    if not text:
        return None
    words = [w for w in text.replace(",", " ").split() if w not in GENERIC_WORDS]
    if not words:
        return None
    cands = [" ".join(words)]
    # 구체적인 지역명(뒤쪽 단어)부터 시도하고, 도 이름만 있는 경우는 마지막에만 쓴다 (도 중심 좌표로 추측하지 않음)
    for w in reversed(words):
        if w not in PROVINCES and w not in cands:
            cands.append(w)
    for c in cands:
        try:
            data, _ = call("geo", "/geo/1.0/direct", {"q": f"{c},KR", "limit": 1})
        except RuntimeError:
            return None
        if data and data[0].get("country") == "KR":
            d = data[0]
            name = (d.get("local_names") or {}).get("ko") or d.get("name")
            return {"name": name, "lat": round(d["lat"], 4), "lon": round(d["lon"], 4), "note": f"'{c}'로 좌표 확인"}
    return None


# ---------- 분석 ----------

def kr_grade(pm, kind):
    if pm is None:
        return "확인 불가"
    cut = (30, 80, 150) if kind == "pm10" else (15, 35, 75)
    return "좋음" if pm <= cut[0] else "보통" if pm <= cut[1] else "나쁨" if pm <= cut[2] else "매우 나쁨"


GRADE_RANK = {"좋음": 0, "보통": 1, "나쁨": 2, "매우 나쁨": 3, "확인 불가": -1}
AIR_ADVICE = {"좋음": "일반적인 야외활동 가능", "보통": "일반적인 야외활동 가능, 민감군 주의",
              "나쁨": "장시간 야외활동·격렬한 운동 주의, 마스크 권장", "매우 나쁨": "야외활동 최소화, 실내 활동 권장, 마스크 착용",
              "확인 불가": "확인 불가"}


def worse(a, b):
    return a if GRADE_RANK[a] >= GRADE_RANK[b] else b


def air_summary(comp):
    pm10, pm25 = comp.get("pm10"), comp.get("pm2_5")
    g = worse(kr_grade(pm10, "pm10"), kr_grade(pm25, "pm25"))
    return pm10, pm25, g


def precip(it):
    return (it.get("rain") or {}).get("3h", 0), (it.get("snow") or {}).get("3h", 0)


def is_snow(it):
    return precip(it)[1] > 0 or it["weather"][0]["main"] == "Snow"


def is_rain(it):
    return precip(it)[0] > 0 or it["weather"][0]["main"] in ("Rain", "Drizzle", "Thunderstorm")


def day_items(fc, day: date):
    return [it for it in fc["list"] if at(it["dt"]).date() == day]


def slot_summary(items):
    if not items:
        return None
    descs = Counter(it["weather"][0]["description"] for it in items)
    snow = any(is_snow(it) for it in items)
    rain = any(is_rain(it) for it in items)
    sky = "눈" if snow else "비" if rain else descs.most_common(1)[0][0]
    temps = [it["main"]["temp"] for it in items]
    feels = [it["main"]["feels_like"] for it in items]
    pop = max(int(round(it.get("pop", 0) * 100)) for it in items)
    r = round(sum(precip(it)[0] for it in items), 1)
    s = round(sum(precip(it)[1] for it in items), 1)
    wind = max(it["wind"]["speed"] for it in items)
    return {"sky": sky, "tmin": min(temps), "tmax": max(temps), "fmin": min(feels), "fmax": max(feels),
            "pop": pop, "rain": r, "snow": s, "wind": wind, "n": len(items)}


def slot_action(s):
    if s is None:
        return "-"
    acts = []
    if s["snow"] > 0 or s["sky"] == "눈":
        acts.append("눈 — 미끄럼·교통 지연 주의")
    elif s["rain"] > 0 or (s["pop"] >= 60):
        acts.append("우산 준비" + (f" (예상 {s['rain']}mm)" if s["rain"] else " (강수량 적거나 없음)"))
    elif s["pop"] >= 40:
        acts.append("작은 우산 권장")
    if s["wind"] >= 9:
        acts.append("강풍 주의")
    if s["fmin"] <= -10:
        acts.append("한파 — 방한")
    if s["fmax"] >= 33:
        acts.append("폭염 — 수분·휴식")
    if s["tmin"] <= 0 and (s["rain"] > 0 or s["snow"] > 0):
        acts.append("결빙 주의")
    return ", ".join(acts) or "정상 이동"


CLOTHES = [(28, "반팔, 통풍이 잘되는 옷"), (23, "반팔, 얇은 셔츠"), (20, "긴팔, 얇은 겉옷"), (17, "가디건, 얇은 재킷"),
           (12, "재킷, 니트"), (9, "코트, 두꺼운 겉옷"), (5, "겨울 외투, 보온 의류"), (-99, "패딩, 방한용품")]


def clothes_for(t):
    for lim, c in CLOTHES:
        if t >= lim:
            return c
    return CLOTHES[-1][1]


def outfit(day_sum, slots):
    """체감온도 우선. 낮(06~21시) 체감 최저 기준 겉옷."""
    base_t = day_sum["fmin"]
    main = clothes_for(base_t)
    coat = "필요" if base_t < 17 else "얇은 겉옷 정도" if base_t < 23 else "불필요"
    extra = []
    if day_sum["tmax"] - day_sum["tmin"] >= 10:
        extra.append("일교차 큼 — 겹쳐 입기")
    if day_sum["wind"] >= 7:
        extra.append("바람 — 방풍 의류")
    if day_sum["fmin"] <= 4:
        extra.append("목도리·장갑")
    items = []
    if any(s and (s["rain"] > 0 or s["pop"] >= 60) and s["sky"] != "눈" for s in slots.values()):
        items += ["우산", "방수 신발"]
    elif any(s and s["pop"] >= 40 for s in slots.values()):
        items.append("작은 우산")
    if any(s and (s["snow"] > 0 or s["sky"] == "눈") for s in slots.values()):
        items = [i for i in items if i != "작은 우산"] + ["우산", "미끄럼 방지 신발"]
    return {"clothes": main + (" / " + ", ".join(extra) if extra else ""), "coat": coat,
            "items": ", ".join(dict.fromkeys(items)) or "특별한 준비물 없음"}


# ---------- 일정 ----------

OUTDOOR_WORDS = ("외근", "외부", "거래처", "출장", "현장", "출퇴근", "이동", "운동", "산책", "러닝", "조깅", "등산", "캠핑",
                 "낚시", "여행", "관광", "축제", "공연", "경기", "관람", "바비큐", "결혼식", "행사", "촬영", "골프",
                 "레저", "자전거", "야외", "헬스장")
INDOOR_WORDS = ("회의", "회의실", "사내", "교육", "세미나", "발급", "방문", "병원", "은행", "관공서", "회식", "식사",
                "미용실", "면허", "카페", "식당")


def classify(title, loc):
    text = f"{title} {loc}".lower()
    if any(w in text for w in ONLINE_WORDS):
        return "온라인", "이동 없음"
    if any(w in text for w in ("야외", "outdoor")):
        return "야외", "제목·장소에 '야외'"
    hit = next((w for w in OUTDOOR_WORDS if w in text), None)
    if hit and hit != "헬스장":
        return "야외", f"'{hit}'"
    hit_in = next((w for w in INDOOR_WORDS if w in text), None) or ("헬스장" if "헬스장" in text else None)
    if hit_in:
        return "실내", f"'{hit_in}' — 이동 과정 날씨 고려"
    return "실내", "실내외 확인 필요 — 이동 과정 날씨 고려"


def load_events(day: date):
    """구글·노션 일정을 읽는다. 실패한 쪽은 오류 문구로 돌려준다."""
    sys.path.insert(0, str(HERE))
    events, errors = [], []
    gids = set()
    try:
        import fetch_calendar as fc
        tok = fc.access_token()
        start = datetime(day.year, day.month, day.day, tzinfo=KST)
        data = fc.api("GET", "/calendars/primary/events", tok, {
            "timeMin": start.isoformat(), "timeMax": (start + timedelta(days=1)).isoformat(),
            "singleEvents": "true", "orderBy": "startTime", "timeZone": "Asia/Seoul", "maxResults": 100})
        for e in data.get("items", []):
            if e.get("status") == "cancelled":
                continue
            s, en = e.get("start", {}), e.get("end", {})
            allday = "date" in s
            st = None if allday else datetime.fromisoformat(s["dateTime"]).astimezone(KST)
            et = None if allday else datetime.fromisoformat(en["dateTime"]).astimezone(KST)
            gids.add(e.get("id"))
            if e.get("recurringEventId"):
                gids.add(e["recurringEventId"])
            events.append({"title": e.get("summary", "(제목 없음)"), "loc": e.get("location", ""), "start": st, "end": et,
                           "allday": allday, "src": "구글"})
    except SystemExit as x:
        errors.append(f"구글 캘린더 확인 불가 ({x})")
    except Exception as x:
        errors.append(f"구글 캘린더 확인 불가 ({type(x).__name__})")
    try:
        import notion_calendar as nc
        for p in nc.query_range(day, 1):
            f = nc.body_fields(nc.body_blocks(p["id"]))
            v = nc.page_view(p, f)
            if v.get("google_id") and v["google_id"] in gids:
                for ev in events:
                    if ev["src"] == "구글" and ev["title"] == v["title"]:
                        ev["src"] = "구글+노션"
                continue
            d = v.get("date") or {}
            s, e = nc.parse_notion_date(d.get("start")), nc.parse_notion_date(d.get("end"))
            allday = not isinstance(s, datetime)
            events.append({"title": v["title"], "loc": v.get("location", ""), "start": None if allday else s,
                           "end": None if allday else (e or s), "allday": allday, "src": "노션"})
    except SystemExit as x:
        errors.append(f"노션 캘린더 확인 불가 ({x})")
    except Exception as x:
        errors.append(f"노션 캘린더 확인 불가 ({type(x).__name__})")
    events.sort(key=lambda e: (e["start"] or datetime(day.year, day.month, day.day, tzinfo=KST)))
    return events, errors


RISK = ["양호", "주의", "경고"]


def event_weather(ev, day, loc_info, fc, air_fc):
    """일정 시간대(시작 1시간 전 ~ 종료)의 예보로 영향·위험도·행동 제안."""
    if ev["allday"]:
        w0 = datetime(day.year, day.month, day.day, 6, tzinfo=KST)
        w1 = w0.replace(hour=21)
    else:
        w0, w1 = ev["start"] - timedelta(hours=1), max(ev["end"], ev["start"])
    items = [it for it in fc["list"] if at(it["dt"]) <= w1 and at(it["dt"]) + timedelta(hours=3) > w0]
    if not items:
        return {"impact": "예보 범위 밖 또는 지난 시간 — 확인 불가", "risk": "확인 불가", "act": "-"}
    s = slot_summary(items)
    kind = ev["kind"]
    lvl, acts, notes = 0, [], []
    if kind == "온라인":
        return {"impact": f"{s['sky']}, {rng(s['tmin'], s['tmax'])} — 이동 없음", "risk": "양호", "act": "날씨 영향 없음"}
    outdoor = kind == "야외"
    if s["snow"] > 0 or s["sky"] == "눈":
        lvl = max(lvl, 2 if (outdoor and s["snow"] >= 1) else 1)
        acts.append("이동 시간 여유 있게, 미끄럼 방지 신발")
        notes.append(f"눈(강수 확률 {s['pop']}%, 예상 {s['snow']}mm)")
    elif s["rain"] > 0 or s["pop"] >= 60:
        lvl = max(lvl, 2 if (outdoor and s["rain"] >= 5) else 1)
        acts.append("우산 준비" + (", 실내 대체 또는 시간 변경 검토" if outdoor and s["rain"] >= 5 else ""))
        notes.append(f"비(강수 확률 {s['pop']}%, 예상 {s['rain']}mm)")
    elif s["pop"] >= 40:
        lvl = max(lvl, 1)
        acts.append("작은 우산 권장")
        notes.append(f"강수 확률 {s['pop']}%")
    if s["wind"] >= 14 and outdoor:
        lvl = 2
        acts.append("강풍 — 야외 활동 시간 변경 검토")
    elif s["wind"] >= 9:
        lvl = max(lvl, 1)
        acts.append("바람 — 방풍 의류")
    if s["fmin"] <= -15 and outdoor:
        lvl = 2
        acts.append("한파 — 야외 체류 최소화")
    elif s["fmin"] <= -5:
        lvl = max(lvl, 1)
        acts.append("보온 (체감 영하)")
    if s["fmax"] >= 35 and outdoor:
        lvl = 2
        acts.append("폭염 — 한낮 피하기, 수분")
    elif s["fmax"] >= 31:
        lvl = max(lvl, 1)
        acts.append("더위 — 수분 섭취")
    if s["tmin"] <= 0 and (s["rain"] > 0 or s["snow"] > 0):
        lvl = max(lvl, 1)
        acts.append("결빙 주의")
    if outdoor and air_fc:
        pts = [a for a in air_fc["list"] if w0 <= at(a["dt"]) <= w1] or air_fc["list"][:1]
        g = "좋음"
        for a in pts:
            g = worse(g, air_summary(a["components"])[2])
        if g in ("나쁨", "매우 나쁨"):
            lvl = max(lvl, 2 if g == "매우 나쁨" else 1)
            acts.append(f"대기질 {g} — 마스크, 장시간 야외활동 주의")
            notes.append(f"대기질 {g}")
    impact = f"{s['sky']}, {rng(s['tmin'], s['tmax'])} (체감 {deg(s['fmin'])}°C)"
    if notes:
        impact += " / " + ", ".join(notes)
    if kind == "실내":
        impact += " — 이동 과정 기준"
    return {"impact": impact, "risk": RISK[lvl], "act": ", ".join(dict.fromkeys(acts)) or "정상 진행"}


# ---------- 브리핑 ----------

def wind_dir(deg):
    if deg is None:
        return ""
    return ["북", "북동", "동", "남동", "남", "남서", "서", "북서"][int((deg % 360) / 45 + 0.5) % 8] + "풍"


def build(day: date, with_calendar: bool) -> tuple:
    now = datetime.now(KST)
    lines, problems = [], []
    today = day == now.date()
    try:
        fc, fc_t = get_forecast(SEOUL)
    except RuntimeError as e:
        raise SystemExit(f"[실패] 서울 예보 조회 실패: {e}")
    cur, cur_t = (None, None)
    if today:
        try:
            cur, cur_t = get_weather(SEOUL)
        except RuntimeError as e:
            problems.append(f"현재 날씨 확인 불가: {e}")
    air_now = air_fc = None
    try:
        if today:
            air_now, _ = get_air(SEOUL)
        air_fc, air_t = get_air_fc(SEOUL)
    except RuntimeError as e:
        problems.append(f"대기질 확인 불가: {e}")

    items = day_items(fc, day)
    last_fc = at(fc["list"][-1]["dt"])
    if not items:
        raise SystemExit(f"[중단] {day} 은(는) 예보 범위 밖입니다. (예보 마지막: {last_fc:%Y-%m-%d %H:%M}) — 확인 불가")
    temps = [it["main"]["temp"] for it in items] + ([cur["main"]["temp"]] if cur else [])
    day_rng = [it for it in items if 6 <= at(it["dt"]).hour <= 21] or items
    day_sum = slot_summary(day_rng)
    day_sum["tmin"], day_sum["tmax"] = min(temps), max(temps)
    if cur:
        day_sum["fmin"] = min(day_sum["fmin"], cur["main"]["feels_like"])
        day_sum["fmax"] = max(day_sum["fmax"], cur["main"]["feels_like"])
    slots = {name: slot_summary([it for it in items if a <= at(it["dt"]).hour < b]) for name, a, b in SLOTS}
    partial = today and at(items[0]["dt"]).hour > 0

    # 요약 문장
    seq = [f"{n}에는 {s['sky']}" for n, s in slots.items() if s]
    pops = max(s["pop"] for s in slots.values() if s)
    summary = f"{day:%m월 %d일} 서울은 " + ", ".join(seq) + " 예보입니다."
    if pops < 30:
        summary += " 비나 눈 소식은 거의 없습니다."
    sk = [n for n, s in slots.items() if s and (s["snow"] > 0 or s["sky"] == "눈")]
    rn = [n for n, s in slots.items() if s and (s["rain"] > 0 or s["pop"] >= 60) and s["sky"] != "눈"]
    if sk:
        summary += f" {'·'.join(sk)}에 눈이 예상되니 이동에 여유를 두세요."
    if rn:
        summary += f" {'·'.join(rn)}에 비 가능성이 높으니 우산을 챙기세요."

    L = lines.append
    L("## 오늘의 날씨 브리핑" if today else f"## {day:%Y-%m-%d} 날씨 브리핑")
    L(f"- 지역: 서울 (위도 {SEOUL['lat']}, 경도 {SEOUL['lon']})")
    L(f"- 기준 날짜 및 시간: {now:%Y-%m-%d %H:%M} (Asia/Seoul)")
    L(f"- 데이터 조회 시각: 예보 {hm(fc_t)}" + (f" / 현재 날씨 {hm(cur_t)} (관측 {hm(cur['dt'])})" if cur else "")
      + (f" / 대기질 예보 {hm(air_t)}" if air_fc else ""))
    L(f"- 요약: {summary}")
    L("")
    if cur:
        L(f"- 오늘의 날씨: {cur['weather'][0]['description']} (현재 관측)")
        L(f"- 현재 기온: {cur['main']['temp']:.1f}°C")
        L(f"- 체감온도: {cur['main']['feels_like']:.1f}°C")
        L(f"- 습도: {cur['main']['humidity']}%")
        L(f"- 풍속: {cur['wind']['speed']} m/s {wind_dir(cur['wind'].get('deg'))}")
    else:
        L(f"- 오늘의 날씨: {day_sum['sky']} (예보)")
        L(f"- 체감온도: {rng(day_sum['fmin'], day_sum['fmax'])} (예보, 06~21시)")
        L(f"- 풍속: 최대 {day_sum['wind']} m/s (예보)")
    L(f"- 최저 / 최고 기온: {day_sum['tmin']:.1f} / {day_sum['tmax']:.1f}°C" + (" (남은 시간 예보 + 현재 관측 기준)" if partial else " (예보)"))
    L(f"- 강수 확률: 최대 {pops}% / 예상 강수량: 비 {sum(s['rain'] for s in slots.values() if s):.1f}mm, "
      f"눈 {sum(s['snow'] for s in slots.values() if s):.1f}mm (예보)")
    L("")

    L("### 대기질")
    if today and air_now:
        pm10, pm25, g = air_summary(air_now["list"][0]["components"])
        aqi = air_now["list"][0]["main"]["aqi"]
        L(f"- 미세먼지 PM10: {pm10:.0f} μg/m³ ({kr_grade(pm10, 'pm10')})")
        L(f"- 초미세먼지 PM2.5: {pm25:.0f} μg/m³ ({kr_grade(pm25, 'pm25')})")
        L(f"- 대기질 상태 (환경부 기준): {g}  ※ OpenWeather AQI {aqi}/5 (별도 체계)")
    elif air_fc:
        pts = [a for a in air_fc["list"] if at(a["dt"]).date() == day]
        if pts:
            p10 = max(a["components"]["pm10"] for a in pts)
            p25 = max(a["components"]["pm2_5"] for a in pts)
            g = worse(kr_grade(p10, "pm10"), kr_grade(p25, "pm25"))
            L(f"- 미세먼지 PM10: 최대 {p10:.0f} μg/m³ ({kr_grade(p10, 'pm10')}, 예보)")
            L(f"- 초미세먼지 PM2.5: 최대 {p25:.0f} μg/m³ ({kr_grade(p25, 'pm25')}, 예보)")
            L(f"- 대기질 상태 (환경부 기준): {g}")
        else:
            g = "확인 불가"
            L("- 대기질: 확인 불가 (대기질 예보 범위 밖)")
    else:
        g = "확인 불가"
        L("- 대기질: 확인 불가")
    L(f"- 야외활동 권장 여부: {AIR_ADVICE[g]}")
    if air_fc and today:
        pts = [a for a in air_fc["list"] if at(a["dt"]).date() == day and at(a["dt"]) >= now]
        good = [at(a["dt"]).strftime("%H시") for a in pts if air_summary(a["components"])[2] in ("좋음", "보통")]
        if good:
            L(f"- 환기 참고: 오늘 남은 시간 중 대기질 '보통' 이상인 시간 — {good[0]}~{good[-1]} 사이 (예보)")
    L("")

    L("### 시간대별 날씨 (3시간 간격 예보 기준)")
    L("| 시간대 | 날씨 | 기온 | 강수 확률 | 예상 강수량 | 주요 주의사항 |")
    L("|---|---|---|---|---|---|")
    for name, a, b in SLOTS:
        s = slots[name]
        if not s:
            if cur and a <= at(cur["dt"]).hour < b:
                L(f"| {name} ({a:02d}~{b:02d}시) | {cur['weather'][0]['description']} (현재 관측 {at(cur['dt']):%H:%M}) | "
                  f"{cur['main']['temp']:.0f}°C (체감 {cur['main']['feels_like']:.0f}) | - | - | 예보 없음, 관측값만 |")
            else:
                L(f"| {name} ({a:02d}~{b:02d}시) | 데이터 없음 (지난 시간) | - | - | - | - |")
            continue
        amt = (f"눈 {s['snow']}mm" if s["snow"] else "") + (f" 비 {s['rain']}mm" if s["rain"] else "")
        L(f"| {name} ({a:02d}~{b:02d}시) | {s['sky']} | {rng(s['tmin'], s['tmax'])} (체감 {deg(s['fmin'])}) | "
          f"{s['pop']}% | {amt.strip() or '없음'} | {slot_action(s)} |")
    L("")

    o = outfit(day_sum, slots)
    L("### 오늘의 옷차림")
    L(f"- 추천 의류: {o['clothes']} (체감 최저 {deg(day_sum['fmin'])}°C 기준)")
    L(f"- 외투 필요 여부: {o['coat']}")
    L(f"- 우산 및 준비물: {o['items']}")
    L("")

    L("### 일정별 날씨 영향")
    evs, cal_err = ([], [])
    if with_calendar:
        evs, cal_err = load_events(day)
    loc_cache = {}
    outdoor_cnt = 0
    risky = []
    if not with_calendar:
        L("- 일정 확인 안 함 (--no-calendar)")
    elif not evs:
        L("- 등록된 일정이 없습니다." if not cal_err else "- 일정 확인 불가")
    else:
        L("| 일정 | 장소 | 시간 | 분류 | 날씨 영향 | 위험도 | 추천 행동 |")
        L("|---|---|---|---|---|---|---|")
        for ev in evs:
            ev["kind"], why = classify(ev["title"], ev["loc"])
            outdoor_cnt += ev["kind"] == "야외"
            place, data = "서울(기본)", (fc, air_fc)
            if ev["kind"] != "온라인" and ev["loc"]:
                g_ = loc_cache.get(ev["loc"]) if ev["loc"] in loc_cache else loc_cache.setdefault(ev["loc"], geocode(ev["loc"]))
                if g_ is None:
                    place = f"{ev['loc']} → 지역 확인 불가, 서울 기준 (장소 확인 필요)"
                elif "서울" in g_["name"] or dist_km(g_, SEOUL) <= 3:
                    place = f"{ev['loc']} (서울)"
                else:
                    try:
                        data = (get_forecast(g_)[0], get_air_fc(g_)[0])
                        place = f"{ev['loc']} ({g_['name']} 날씨로 조회)"
                    except RuntimeError as e:
                        place = f"{ev['loc']} ({g_['name']}) — 날씨 확인 불가"
                        data = None
            elif ev["kind"] != "온라인":
                place = "장소 없음 → 서울 기준"
            when = "종일" if ev["allday"] else (f"{ev['start']:%H:%M}" + (f"~{ev['end']:%H:%M}" if ev["end"] and ev["end"] != ev["start"] else ""))
            r = event_weather(ev, day, None, *data) if data else {"impact": "확인 불가", "risk": "확인 불가", "act": "-"}
            if r["risk"] in ("주의", "경고"):
                risky.append((ev, r))
            L(f"| {ev['title']} ({ev['src']}) | {place} | {when} | {ev['kind']} ({why}) | {r['impact']} | {r['risk']} | {r['act']} |")
        if outdoor_cnt == 0:
            L("")
            L("- 현재 등록된 야외 일정이 없습니다.")
    for e in cal_err:
        L(f"- {e}")
    L("")

    L("### 오늘의 컨디션 관리")
    tips = []
    if day_sum["tmax"] - day_sum["tmin"] >= 10:
        tips.append(f"일교차 {day_sum['tmax'] - day_sum['tmin']:.0f}°C — 아침·저녁 체온 관리, 겹쳐 입기")
    if day_sum["fmin"] <= 0:
        tips.append("체감 영하 — 보온, 따뜻한 물 자주 마시기")
    if day_sum["fmax"] >= 28:
        tips.append("더위 — 수분 섭취와 그늘 휴식")
    hum = [it["main"]["humidity"] for it in day_rng]
    if min(hum) <= 40:
        tips.append(f"건조(습도 최저 {min(hum)}%) — 수분 섭취, 보습")
    if max(hum) >= 80 and day_sum["tmax"] >= 25:
        tips.append("높은 습도 — 불쾌감, 통풍 잘되는 옷")
    clear = sum(1 for it in day_rng if it["weather"][0]["main"] == "Clear")
    if clear >= 2 and day_sum["tmax"] >= 20:
        tips.append("맑고 따뜻함 — 자외선 차단")
    if g in ("나쁨", "매우 나쁨"):
        tips.append(f"대기질 {g} — {AIR_ADVICE[g]}")
    if any(s and (s["rain"] > 0 or s["snow"] > 0 or s["wind"] >= 9) for s in slots.values()):
        tips.append("강수·바람 — 외부 활동 피로도 증가, 이동 일정 여유 있게")
    tips = tips or ["특별한 날씨 부담 없음 — 평소대로 관리"]
    for t in tips:
        L(f"- {t}")
    L("- 개인 건강 상태는 판단하지 않으며, 위 내용은 일반적인 생활 관리 참고 정보입니다.")
    L("")

    L("### 오늘의 핵심 행동 추천")
    top = []
    for ev, r in sorted(risky, key=lambda x: -RISK.index(x[1]["risk"])):
        top.append(f"[{r['risk']}] {ev['title']}: {r['act']}")
    if any(s and (s["snow"] > 0 or s["sky"] == "눈") for s in slots.values()):
        top.append("눈 예보 — 이동 시간 여유, 미끄럼 방지 신발")
    if "우산" in o["items"]:
        top.append(f"우산 챙기기 ({', '.join(rn + sk) or '강수 가능 시간대'})")
    top.append(f"옷차림: {o['clothes'].split(' / ')[0]}" + (" + 목도리·장갑" if "목도리" in o["clothes"] else ""))
    if g in ("나쁨", "매우 나쁨"):
        top.append(f"대기질 {g} — 마스크")
    top.append(tips[0])
    for i, t in enumerate(list(dict.fromkeys(top))[:3], 1):
        L(f"{i}. {t}")
    return lines, problems


def write_briefing(lines, day):
    section = "\n".join([MARK_START, *lines, MARK_END])
    if BRIEFING_FILE.exists():
        text = BRIEFING_FILE.read_text(encoding="utf-8")
        if text.count(MARK_START) != 1 or text.count(MARK_END) != 1:
            if MARK_START in text or MARK_END in text:
                raise SystemExit("[중단] daily_briefing.md 의 날씨 섹션 표시가 깨져 있어 수정하지 않았습니다. (기존 내용 보존)")
            new = text.rstrip() + "\n\n" + section + "\n"
            how = "날씨 섹션 추가"
        else:
            a, b = text.index(MARK_START), text.index(MARK_END) + len(MARK_END)
            new = text[:a] + section + text[b:]
            how = "날씨 섹션 갱신"
    else:
        new = ("# 데일리 브리핑\n\n> 날씨 섹션은 `scripts/weather_check.py --write-briefing` 이 갱신한다. "
               "다른 섹션은 이 스크립트가 건드리지 않는다.\n\n" + section + "\n")
        how = "새 파일 생성 (날씨 섹션만)"
    BRIEFING_FILE.write_text(new, encoding="utf-8")
    return how


def main() -> int:
    global USE_CACHE
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="NANA 날씨 기반 데일리 브리핑 (OpenWeather)")
    ap.add_argument("--check", action="store_true", help="연결 확인만")
    ap.add_argument("--date", help="YYYY-MM-DD (기본: 오늘, Asia/Seoul)")
    ap.add_argument("--no-calendar", action="store_true", help="일정 없이 날씨만")
    ap.add_argument("--write-briefing", action="store_true", help="daily_briefing.md 날씨 섹션 갱신")
    ap.add_argument("--no-cache", action="store_true", help="캐시 무시")
    args = ap.parse_args()
    USE_CACHE = not args.no_cache
    CACHE.update(load_cache())
    api_key()
    try:
        if args.check:
            for label, fn in (("현재 날씨", get_weather), ("예보", get_forecast), ("대기질", get_air), ("대기질 예보", get_air_fc)):
                try:
                    data, t = fn(SEOUL)
                    print(f"[확인] {label}: 성공 (조회 {hm(t)})")
                except RuntimeError as e:
                    print(f"[실패] {label}: {e}")
            return 0
        day = datetime.strptime(args.date, "%Y-%m-%d").date() if args.date else datetime.now(KST).date()
        lines, problems = build(day, not args.no_calendar)
        print("\n".join(lines))
        for p in problems:
            print(f"\n[문제] {p}")
        if args.write_briefing:
            how = write_briefing(lines, day)
            print(f"\n[기록] {BRIEFING_FILE} — {how}")
        print(f"\n[조회] API 호출 {STATS['api']}회, 캐시 사용 {STATS['cache']}회")
        return 0
    finally:
        save_cache()


if __name__ == "__main__":
    sys.exit(main())
