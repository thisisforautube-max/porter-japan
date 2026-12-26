#!/usr/bin/env python3
"""아마존 재팬 요시다 포터(吉田カバン PORTER) 가방 가격 감시 → PWA용 data.json 생성.

수집 전략 (아마존 503 과다 요청 방어)
---------------------------------------------------------------
1. 검색 목록 페이지 위주로 가볍게 전체 수집
   - 8개 검색어(吉田カバン PORTER バッグ / リュック / ショルダーバッグ / トートバッグ /
     ボストンバッグ / ウェストバッグ / メッセンジャーバッグ / サコッシュ) × 최대 10페이지
   - 페이지 사이 1.5~3.0초 랜덤 간격, 한 페이지에서 새 ASIN이 없으면 그 검색어는 종료
2. 상세 페이지는 '확인이 필요한 상품만' 우선순위로 추려 제한된 개수(기본 40개)만 조회
   ① 쿠폰·세일 의심(검색 카드에 표기)  ② 신규  ③ 가격 변동  ④ 포인트(%) 변동
   ⑤ 프라임 미확인(남은 예산으로 하루 조금씩 해소)
   - 상세 요청 사이 1.5~3.0초 랜덤 간격, 실패해도 재시도 폭주 없이 넘어감
3. 503 / 429 / 캡차 감지 시 즉시 중단
   - 남은 요청을 모두 멈춤 (재시도 반복 없음)
   - 부분 결과 + 이전 스냅샷을 합쳐 data.json만 갱신하고, prev_day_snapshot.json은 그대로 둠
     (다음 정상 실행에서 비교할 수 있게)
4. 전일 최종 스냅샷(prev_day_snapshot.json) 대비 *특이사항 계산
   - 신규 등록 / 가격 인하 / 가격 인상 / 쿠폰·세일 발생 / 목록 내려감
5. 엔화→원화 환율은 open.er-api.com에서 실시간 조회(실패 시 이전 값 유지)

사용
----
    python3 scrape.py                      # 매일 13:00 KST 자동 실행용
    python3 scrape.py --max-details 0      # 상세 조회 없이 검색 목록만 (가장 가벼움)
    python3 scrape.py --max-search-pages 1 --limit-queries 1 --max-details 2 --dry-run
"""
from __future__ import annotations

import argparse
import io
import json
import math
import random
import re
import statistics
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import requests
from lxml import html as LH
from PIL import Image

# ---------------------------------------------------------------------------
# 상수
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
THUMBS_DIR = ROOT / "thumbs"
DATA_PATH = ROOT / "data.json"
PREV_PATH = ROOT / "prev_day_snapshot.json"

BASE = "https://www.amazon.co.jp"
DP_URL = BASE + "/dp/{asin}"
SEARCH_URL = BASE + "/s?k={query}"
RATE_API = "https://open.er-api.com/v6/latest/JPY"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ja-JP,ja;q=0.9,en;q=0.8",
    "sec-ch-ua": '"Chromium";v="131", "Google Chrome";v="131", "Not_A Brand";v="24"',
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "document",
    "sec-fetch-mode": "navigate",
    "sec-fetch-site": "none",
    "sec-fetch-user": "?1",
    "upgrade-insecure-requests": "1",
}

SEARCH_QUERIES = [
    "吉田カバン PORTER バッグ",
    "吉田カバン PORTER リュック",
    "吉田カバン PORTER ショルダーバッグ",
    "吉田カバン PORTER トートバッグ",
    "吉田カバン PORTER ボストンバッグ",
    "吉田カバン PORTER ウェストバッグ",
    "吉田カバン PORTER メッセンジャーバッグ",
    "吉田カバン PORTER サコッシュ",
]

KST = timezone(timedelta(hours=9))
WEEKDAY_KR = "월화수목금토일"

# 요시다카반(PORTER) 가방 판별 규칙 — 2026-12-22 전체 수집본(가방 868 / 소품 95)과 동일하게 재현됨
YOSHIDA_RE = re.compile(
    r"(PORTER|ポーター|吉田カバン|吉田鞄|ポーターガール|PORTER GIRL|ポータークラシック|PORTER CLASSIC|LUGGAGE ?LABEL|ラゲッジレーベル)",
    re.I,
)
OTHER_BRAND_RE = re.compile(r"(Flowfold|フローフォールド)", re.I)
ACCESSORY_RE = re.compile(
    r"(財布|ウォレット|wallet|コインケース|小銭|カードケース|キーケース|キーホルダー|パスケース|パスホルダー|"
    r"名刺|ペンケース|パスポートケース|IDホルダー|IDケース|化粧ケース|携帯ケース|デジカメケース|"
    r"シューホース|タイニーパース|ドキュメントケース|パソコンケース|PCケース|ガーメントケース|"
    r"ポーチ|ポ－チ|ポ.チ|MISC)",
    re.I,
)
BAGLIKE_RE = re.compile(
    r"(ショルダー|サコッシュ|クラッチ|2WAY|2way|2ウェイ|ブリーフ|ビジネスバッグ|リュック|デイパック|DAYPACK|"
    r"バックパック|トート|ボストン|ダッフル|ハンドバッグ|ウェストポーチ|ウエストポーチ|セカンドバッグ)",
    re.I,
)

DEFAULT_SEARCH_DELAY = (1.5, 3.0)
DEFAULT_DETAIL_DELAY = (1.5, 3.0)
DEFAULT_MAX_SEARCH_PAGES = 10
DEFAULT_MAX_DETAILS = 40
DEFAULT_MAX_THUMBS = 80
THUMB_SIZE = 160
THUMB_QUALITY = 72


class BlockedError(Exception):
    """아마존 503/429/캡차 감지 — 남은 요청을 즉시 중단한다."""


# ---------------------------------------------------------------------------
# 공통 유틸
# ---------------------------------------------------------------------------
def clean(s: Any) -> str:
    if s is None:
        return ""
    return re.sub(r"\s+", " ", str(s)).strip()


def yen_int(s: Any) -> Optional[int]:
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return int(s)
    m = re.search(r"[\d,]+", str(s))
    if not m:
        return None
    try:
        return int(m.group(0).replace(",", ""))
    except ValueError:
        return None


def now_kst() -> datetime:
    return datetime.now(KST)


# ---------------------------------------------------------------------------
# 네트워크
# ---------------------------------------------------------------------------
def make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    s.cookies.set("i18n-prefs", "JPY", domain=".amazon.co.jp")
    return s


def is_blocked(text: str) -> bool:
    return (
        "checkpoint/continue" in text
        or ("I am human" in text and "Check the box" in text)
        or "Enter the characters you see below" in text
        or "ロボットではない" in text
    )


def fetch_html(session: requests.Session, url: str, kind: str = "page") -> Optional[str]:
    """HTML을 가져온다. 503/429/캡차는 BlockedError로 즉시 중단 신호."""
    try:
        r = session.get(url, timeout=45)
    except requests.RequestException as e:  # noqa: BLE001
        print(f"  [fetch error] {kind} {url[:110]} ({e!r})", file=sys.stderr, flush=True)
        return None
    if r.status_code in (503, 429):
        raise BlockedError(f"HTTP {r.status_code} ({kind})")
    if r.status_code != 200:
        print(f"  [http {r.status_code}] {kind} {url[:110]}", file=sys.stderr, flush=True)
        return None
    if not r.encoding or r.encoding.lower() in ("iso-8859-1", "ascii"):
        r.encoding = "utf-8"
    text = r.text
    if is_blocked(text):
        raise BlockedError(f"captcha ({kind})")
    return text


def ensure_japan_location(session: requests.Session) -> str:
    """배송지 도쿄 100-0001 + JPY 통화로 맞춘다(amazon glow 주소 변경). 실패해도 계속 진행."""
    try:
        r = session.get(BASE + "/", timeout=45)
    except requests.RequestException as e:  # noqa: BLE001
        print(f"  [home error] {e!r}", file=sys.stderr, flush=True)
        return "home-error"
    if r.status_code in (503, 429):
        raise BlockedError(f"HTTP {r.status_code} (home)")
    if r.status_code != 200:
        return f"home-http-{r.status_code}"
    home = r.text
    if is_blocked(home):
        raise BlockedError("captcha (home)")
    if "千代田" in home:
        return "already"

    m = re.search(r"anti-csrftoken-a2z&quot;:&quot;([^&]+)&quot;\}", home)
    if not m:
        return "no-token"
    tok0 = m.group(1)
    try:
        u = (
            BASE
            + "/portal-migration/hz/glow/get-rendered-address-selections?deviceType=desktop&pageType=Search"
            + "&storeContext=generic&actionSource=desktop-modal"
        )
        r2 = session.get(
            u,
            headers={
                "anti-csrftoken-a2z": tok0,
                "x-requested-with": "XMLHttpRequest",
                "referer": BASE + "/",
            },
            timeout=45,
        )
        m2 = re.search(r'CSRF_TOKEN\s*:\s*"([^"]+)"', r2.text)
        if not m2:
            return "no-modal-token"
        r3 = session.post(
            BASE + "/portal-migration/hz/glow/address-change?actionSource=glow",
            json={
                "locationType": "LOCATION_INPUT",
                "zipCode": "1000001",
                "deviceType": "web",
                "storeContext": "generic",
                "pageType": "Search",
                "actionSource": "glow",
            },
            headers={
                "anti-csrftoken-a2z": m2.group(1),
                "content-type": "application/json",
                "accept": "application/json",
                "x-requested-with": "XMLHttpRequest",
                "referer": BASE + "/",
            },
            timeout=45,
        )
        try:
            ok = bool(r3.json().get("isAddressUpdated"))
        except Exception:  # noqa: BLE001
            ok = False
        return "glow" if ok else "glow-failed"
    except requests.RequestException as e:  # noqa: BLE001
        print(f"  [location error] {e!r}", file=sys.stderr, flush=True)
        return "location-error"


def fetch_rate(fallback: float = 8.25, fallback_source: str = "이전 저장 환율") -> Tuple[float, str]:
    """JPY→KRW 실시간 환율 (open.er-api.com, 키 없음). 실패 시 fallback."""
    try:
        r = requests.get(RATE_API, timeout=20)
        d = r.json()
        if d.get("result") == "success" and d.get("rates", {}).get("KRW"):
            rate = float(d["rates"]["KRW"])
            ts = d.get("time_last_update_unix")
            label = ""
            if ts:
                kst = datetime.fromtimestamp(int(ts), tz=timezone.utc).astimezone(KST)
                label = kst.strftime("%Y-%m-%d %H:%M KST")
            return rate, f"exchangerate-api · {label} 기준" if label else "exchangerate-api"
    except Exception as e:  # noqa: BLE001
        print(f"  [rate error] {e!r}", file=sys.stderr, flush=True)
    return fallback, fallback_source


# ---------------------------------------------------------------------------
# 검색 목록 파싱
# ---------------------------------------------------------------------------
def parse_search_page(html: str) -> List[Dict[str, Any]]:
    doc = LH.fromstring(html)
    out: List[Dict[str, Any]] = []
    for it in doc.xpath('//div[@data-component-type="s-search-result"]'):
        asin = (it.get("data-asin") or "").strip()
        if not asin:
            continue
        txt = re.sub(r"\s+", " ", it.text_content())
        h2s = it.xpath(".//h2")
        brand = ""
        title = ""
        for h in h2s:
            cls = h.get("class", "")
            t = clean(h.text_content())
            if "s-line-clamp-1" in cls and not brand:
                brand = t
            elif t and not title:
                title = t
        if not title:
            al = it.xpath(".//h2/@aria-label")
            title = clean(al[-1]) if al else ""

        price = None
        for x in it.xpath('.//span[contains(@class,"a-price")]//span[contains(@class,"a-offscreen")]/text()'):
            if "￥" in x or "¥" in x:
                price = yen_int(x)
                break
        if price is None:
            m = re.search(r"(￥[\d,]+)（[\d]+点", txt)
            if m:
                price = yen_int(m.group(1))

        list_price = None
        for x in it.xpath('.//span[contains(@class,"a-text-price")]/span[contains(@class,"a-offscreen")]/text()'):
            if "￥" in x or "¥" in x:
                list_price = yen_int(x)
                break

        m = re.search(r"([\d,]+)\s*ポイント\s*\((\d+(?:\.\d+)?)%\)", txt)
        points = int(m.group(1).replace(",", "")) if m else None
        pct = float(m.group(2)) if m else None

        coupon = None
        cm = re.search(r"([^\s]{0,24}クーポン[^\s]{0,24})", txt)
        if cm:
            coupon = clean(cm.group(1))[:80]

        sale = None
        if "限定タイムセール" in txt:
            sale = "限定タイムセール"
        elif "タイムセール" in txt:
            sale = "タイムセール"

        prime_icon = bool(it.xpath('.//*[contains(@class,"a-icon-prime") or contains(@class,"s-prime")]'))
        imgs = it.xpath('.//img[contains(@class,"s-image")]/@src')
        image = imgs[0] if imgs else None
        rm = re.search(r"5つ星のうち([\d.]+)", txt)
        rating = None
        if rm:
            try:
                rating = float(rm.group(1))
            except ValueError:
                rating = None
        reviews = None
        rv = re.search(r"5つ星のうち[\d.]+ \(([\d,]+)\)", txt)
        if rv:
            reviews = int(rv.group(1).replace(",", ""))
        avail_note = "オプションを表示" if "オプションを表示" in txt else None

        out.append(
            {
                "asin": asin,
                "brand": clean(brand),
                "title": clean(title),
                "price": price,
                "list_price": list_price,
                "points": points,
                "pct": pct,
                "coupon": coupon,
                "sale": sale,
                "prime_icon": prime_icon,
                "image": image,
                "rating": rating,
                "reviews": reviews,
                "avail_note": avail_note,
            }
        )
    return out


# ---------------------------------------------------------------------------
# 상세 페이지 파싱
# ---------------------------------------------------------------------------
def _first_text(doc: Any, xpaths: List[str], must: Tuple[str, ...] = ()) -> Optional[str]:
    for xp in xpaths:
        for el in doc.xpath(xp):
            tx = clean(el.text_content() if hasattr(el, "text_content") else el)
            if tx and (not must or any(k in tx for k in must)):
                return tx
    return None


def parse_detail_html(asin: str, html: str) -> Dict[str, Any]:
    doc = LH.fromstring(html)
    t = clean((doc.xpath('//*[@id="productTitle"]/text()') or [""])[0])
    if not t:
        tt = doc.xpath("//title/text()")
        t = clean(tt[0]).replace("Amazon | ", "").split(" | ")[0].strip() if tt else ""

    price = None
    for xp in [
        '//*[@id="corePriceDisplay_desktop_feature_div"]//span[contains(@class,"a-price")]/span[contains(@class,"a-offscreen")]/text()',
        '//*[@id="corePrice_feature_div"]//span[contains(@class,"a-price")]/span[contains(@class,"a-offscreen")]/text()',
        '//*[@id="apex_desktop"]//span[contains(@class,"a-price")]/span[contains(@class,"a-offscreen")]/text()',
    ]:
        v = [x.strip() for x in doc.xpath(xp) if ("￥" in x or "¥" in x)]
        if v:
            price = yen_int(v[0])
            break
    if price is None:
        v = [x.strip() for x in doc.xpath('//span[contains(@class,"a-offscreen")]/text()') if ("￥" in x or "¥" in x)]
        if v:
            price = yen_int(v[0])

    list_price = None
    for xp in [
        '//*[@id="corePriceDisplay_desktop_feature_div"]//span[contains(@class,"a-text-price")]/span[contains(@class,"a-offscreen")]/text()',
        '//*[@id="apex_desktop"]//span[contains(@class,"a-text-price")]/span[contains(@class,"a-offscreen")]/text()',
    ]:
        v = [x.strip() for x in doc.xpath(xp) if ("￥" in x or "¥" in x)]
        if v:
            list_price = yen_int(v[0])
            break

    # 포인트: 구매 영역 안의 포인트 블록만
    pdiv = doc.xpath('//*[@id="pointsInsideBuyBox_feature_div"]')
    ptxt = " ".join(clean(p.text_content()) for p in pdiv)
    if not ptxt:
        for xp in [
            '//*[@id="corePriceDisplay_desktop_feature_div"]//*[contains(@class,"a-size-base") and contains(text(),"ポイント")]',
            '//*[@id="apex_desktop"]//*[contains(text(),"ポイント")]',
        ]:
            cand = _first_text(doc, [xp], ("ポイント",))
            if cand:
                ptxt = cand
                break
    m = re.search(r"([\d,]+)\s*(?:pt|ポイント)\s*\((\d+(?:\.\d+)?)%\)", ptxt)
    points = int(m.group(1).replace(",", "")) if m else None
    pct = float(m.group(2)) if m else None

    # 쿠폰: 쿠폰 전용 블록 안에서만 (추천 캐러셀·내비게이션 문구 제외)
    coupon = None
    for xp in [
        '//*[@id="couponBadgeRegularVpc"]',
        '//*[@id="couponBadge"]',
        '//*[contains(@id,"couponBadge")]',
        '//*[contains(@class,"couponBadge")]',
        '//*[contains(@id,"promoPriceBlockMessage")]',
        '//*[contains(@id,"vpcButton")]',
        '//*[contains(@class,"vpcButton")]',
    ]:
        for el in doc.xpath(xp):
            eid = (el.get("id") or "") + " " + " ".join(el.get("class") or [])
            if "nav" in eid.lower():
                continue
            tx = clean(el.text_content())[:140]
            if tx and "クーポン" in tx and re.search(r"(オフ|OFF|%|\d+\s*円)", tx, re.I):
                coupon = tx
                break
        if coupon:
            break

    # 타임세일: 딜 배지 블록 안에서만
    sale = None
    for xp in [
        '//*[contains(@id,"dealBadge")]',
        '//*[contains(@class,"dealBadge")]',
        '//*[contains(@id,"promoPriceBlockMessage")]',
        '//*[contains(@id,"savingsPercentage")]',
    ]:
        for el in doc.xpath(xp):
            tx = clean(el.text_content())[:100]
            if tx and "タイムセール" in tx:
                sale = "タイムセール"
                break
        if sale:
            break

    # 판매자/발송 정보
    seller = ""
    fulfiller = ""
    for e in doc.xpath('//*[@offer-display-feature-name="desktop-merchant-info"]'):
        cls = e.get("class") or []
        tx = clean(e.text_content())
        if "offer-display-feature-text" in cls:
            a_txt = e.xpath(".//a//text()")
            seller = clean(a_txt[0] if a_txt else tx)
    for e in doc.xpath('//*[@offer-display-feature-name="desktop-fulfiller-info"]'):
        cls = e.get("class") or []
        if "offer-display-feature-text" in cls:
            fulfiller = clean(e.text_content())[:100]
    is_fba = ("isAmazonFulfilled=1" in html) or ("isAmazonFulfilled%3D1" in html) or bool(
        doc.xpath('//*[@offer-display-feature-name="desktop-fulfiller-info"]')
    )
    amazon_direct = "Amazon.co.jp" in seller

    av = doc.xpath('//*[@id="availability"]')
    avail = clean(av[0].text_content())[:80] if av else ""

    rm = re.search(r"5つ星のうち([\d.]+)", re.sub(r"\s+", " ", html))
    rating = None
    if rm:
        try:
            rating = float(rm.group(1).rstrip("."))
        except ValueError:
            rating = None

    return {
        "asin": asin,
        "title": t,
        "price": price,
        "list_price": list_price,
        "points": points,
        "pct": pct,
        "coupon": coupon,
        "sale": sale,
        "seller": seller,
        "fulfiller": fulfiller,
        "is_fba": bool(is_fba),
        "amazon_direct": bool(amazon_direct),
        "prime_est": bool(is_fba or amazon_direct),
        "avail": avail,
        "rating": rating,
    }


def detail_is_valid(det: Optional[Dict[str, Any]]) -> bool:
    """상세 레코드 신뢰 조건: 판매자 정보가 있고 'オプションを表示'(부모 ASIN) 페이지가 아닐 것."""
    if not det:
        return False
    if not (det.get("seller") or "").strip():
        return False
    if "P.when" in (det.get("avail") or ""):
        return False
    return True


# ---------------------------------------------------------------------------
# 필터
# ---------------------------------------------------------------------------
def is_yoshida_bag(rec: Dict[str, Any]) -> bool:
    t = (rec.get("brand") or "") + " " + (rec.get("title") or "")
    if OTHER_BRAND_RE.search(t):
        return False
    if not YOSHIDA_RE.search(t):
        return False
    if ACCESSORY_RE.search(t) and not BAGLIKE_RE.search(t):
        return False
    return True


# ---------------------------------------------------------------------------
# 썸네일
# ---------------------------------------------------------------------------
def download_thumbs(session: requests.Session, cards: List[Dict[str, Any]], max_n: int) -> int:
    todo = []
    for c in cards:
        asin = c.get("asin")
        if not asin or not c.get("image"):
            continue
        if (THUMBS_DIR / f"{asin}.jpg").exists():
            continue
        todo.append((asin, c["image"]))
    todo = todo[:max_n]
    saved = 0
    for asin, url in todo:
        try:
            r = session.get(url, timeout=30)
            if r.status_code != 200 or len(r.content) < 300:
                continue
            im = Image.open(io.BytesIO(r.content)).convert("RGB")
            im.thumbnail((THUMB_SIZE, THUMB_SIZE))
            im.save(THUMBS_DIR / f"{asin}.jpg", "JPEG", quality=THUMB_QUALITY)
            saved += 1
        except Exception as e:  # noqa: BLE001
            print(f"  [thumb fail] {asin} {e!r}", file=sys.stderr, flush=True)
        time.sleep(random.uniform(0.4, 0.8))
    return saved


# ---------------------------------------------------------------------------
# 비교/빌드
# ---------------------------------------------------------------------------
def load_prev(path: Path) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    if not path.exists():
        return {}, {}
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d.get("items", {}) or {}, d
    except Exception as e:  # noqa: BLE001
        print(f"  [prev load error] {e!r}", file=sys.stderr, flush=True)
        return {}, {}


def make_prev_label(prev_meta: Dict[str, Any], now: datetime) -> str:
    s = str(prev_meta.get("captured_at_iso") or prev_meta.get("captured_at") or "")
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})", s)
    if not m:
        return "전일 최종"
    y, mo, d, hh, mm = m.groups()
    same_day = (y == now.strftime("%Y")) and (mo == now.strftime("%m")) and (d == now.strftime("%d"))
    prefix = "직전 수집" if same_day else "전일 최종"
    return f"{prefix}({int(mo)}/{int(d)} {hh}:{mm})"


def pick_detail_candidates(
    bags: Dict[str, Dict[str, Any]], prev_items: Dict[str, Dict[str, Any]], max_n: int
) -> List[str]:
    seen = set()
    order: List[Tuple[int, str]] = []

    def add(asin: str, pr: int) -> None:
        if asin in seen:
            return
        seen.add(asin)
        order.append((pr, asin))

    # ① 쿠폰·세일 의심(검색 카드 표기, 전일과 다를 때)
    for asin, it in bags.items():
        prev = prev_items.get(asin)
        c, s = it.get("coupon"), it.get("sale")
        if c or s:
            if not prev or prev.get("coupon") != c or prev.get("sale") != s:
                add(asin, 1)
    # ② 신규
    for asin in bags:
        if asin not in prev_items:
            add(asin, 2)
    # ③ 가격 변동
    for asin, it in bags.items():
        prev = prev_items.get(asin)
        p = it.get("price")
        if prev and prev.get("price") and p is not None and int(p) != int(prev["price"]):
            add(asin, 3)
    # ④ 포인트 적립률 변동
    for asin, it in bags.items():
        prev = prev_items.get(asin)
        if prev and it.get("pct") != prev.get("pct"):
            add(asin, 4)
    # ⑤ 프라임 미확인 → 하루 조금씩 상세로 확인
    for asin in bags:
        prev = prev_items.get(asin)
        if prev is None or prev.get("prime") is None:
            add(asin, 5)
    order.sort(key=lambda x: x[0])  # 같은 우선순위 안에서는 먼저 들어온 순서 유지
    return [a for _, a in order[:max_n]]


def build_record(
    asin: str,
    card: Optional[Dict[str, Any]],
    prev: Optional[Dict[str, Any]],
    det: Optional[Dict[str, Any]],
    rate: float,
    now_iso: str,
) -> Optional[Dict[str, Any]]:
    prev = prev or {}
    thumb_file = THUMBS_DIR / f"{asin}.jpg"
    thumb = f"thumbs/{asin}.jpg" if thumb_file.exists() else None

    if card is None:
        # 부분 수집(차단) 시 이전 스냅샷 그대로 유지
        if not prev:
            return None
        price = int(prev.get("price") or 0)
        if not price:
            return None
        pct = prev.get("pct")
        points = prev.get("points")
        if points is None and pct is not None:
            points = int(round(price * float(pct) / 100.0))
        return {
            "asin": asin,
            "title": prev.get("title") or "",
            "price": price,
            "krw": int(round(price * rate)),
            "points": points,
            "pct": pct,
            "coupon": prev.get("coupon"),
            "coupon_amt": prev.get("coupon_amt"),
            "sale": prev.get("sale"),
            "prime": prev.get("prime"),
            "seller": prev.get("seller"),
            "rating": prev.get("rating"),
            "has_detail": bool(prev.get("has_detail")),
            "thumb": thumb,
            "image": prev.get("image"),
            "url": DP_URL.format(asin=asin),
            "is_new": False,
            "old_price": price,
            "drop": 0,
            "rise": 0,
            "old_coupon": prev.get("coupon"),
            "old_sale": prev.get("sale"),
            "coupon_new": False,
            "changed_at": None,
        }

    price = card.get("price")
    if price is None and prev.get("price"):
        price = int(prev["price"])
    if price is None:
        return None
    price = int(price)

    title = clean((det or {}).get("title")) or clean(card.get("title"))
    if not title and prev.get("title"):
        title = prev["title"]
    if not title:
        brand = card.get("brand") or ""
        if brand:
            title = clean(brand)
    if not title:
        return None

    if detail_is_valid(det):
        prime = bool(det.get("prime_est"))
        seller = det.get("seller") or prev.get("seller")
        has_detail = True
        rating = det.get("rating") or card.get("rating") or prev.get("rating")
    elif prev:
        prime = prev.get("prime")
        seller = prev.get("seller")
        has_detail = bool(prev.get("has_detail"))
        rating = card.get("rating") or prev.get("rating")
    else:
        prime = None
        seller = None
        has_detail = False
        rating = card.get("rating")

    pct = card.get("pct")
    if pct is None and det and det.get("pct") is not None:
        pct = det.get("pct")
    if pct is None and prev:
        pct = prev.get("pct")
    points = card.get("points")
    if points is None:
        if det and det.get("points") is not None:
            points = det.get("points")
        elif pct is not None:
            points = int(round(price * float(pct) / 100.0))
        elif prev:
            points = prev.get("points")

    coupon = card.get("coupon") or ((det or {}).get("coupon")) or None
    sale = card.get("sale") or ((det or {}).get("sale")) or None
    if coupon:
        coupon = clean(coupon)[:80]

    is_new = not bool(prev)
    old_price = None if is_new else prev.get("price")
    if old_price is not None:
        try:
            old_price = int(old_price)
        except (TypeError, ValueError):
            old_price = None
    drop = max(0, (old_price or 0) - price) if old_price is not None else 0
    rise = max(0, price - (old_price or 0)) if old_price is not None else 0

    old_coupon = prev.get("coupon")
    old_sale = prev.get("sale")
    coupon_changed = bool(
        not is_new
        and (coupon or sale)
        and (coupon != old_coupon or sale != old_sale)
    )
    changed = is_new or drop > 0 or rise > 0 or coupon_changed

    return {
        "asin": asin,
        "title": title,
        "price": price,
        "krw": int(round(price * rate)),
        "points": points,
        "pct": pct,
        "coupon": coupon,
        "coupon_amt": None,
        "sale": sale,
        "prime": prime,
        "seller": seller,
        "rating": rating,
        "has_detail": has_detail,
        "thumb": thumb,
        "image": card.get("image") or prev.get("image"),
        "url": DP_URL.format(asin=asin),
        "is_new": is_new,
        "old_price": old_price if old_price is not None else price,
        "drop": drop,
        "rise": rise,
        "old_coupon": old_coupon,
        "old_sale": old_sale,
        "coupon_new": coupon_changed,
        "changed_at": now_iso if changed else None,
    }


def apply_sale_tracking(
    products: List[Dict[str, Any]],
    old_data: Optional[Dict[str, Any]],
    stamp: str,
    allow_drop: bool = True,
) -> None:
    """상품별 최초 발견(first_seen)·최근 할인 진입(last_drop_at) 시각을 data.json에 영구 보존.

    직전 data.json의 같은 ASIN과 비교해 가격이 내려갔거나 쿠폰·세일 표기가 새로 붙으면
    그 시각을 last_drop_at으로 갱신한다. 저장 형식: KST "YYYY-MM-DD HH:MM".
    """
    old_map: Dict[str, Dict[str, Any]] = {}
    for p in (old_data or {}).get("products") or []:
        if isinstance(p, dict) and p.get("asin"):
            old_map[str(p["asin"])] = p
    for p in products:
        op = old_map.get(str(p.get("asin"))) or {}
        fs = str(op.get("first_seen") or stamp)
        ld = str(op.get("last_drop_at") or "")
        try:
            oldp = int(op.get("price")) if op.get("price") is not None else None
        except (TypeError, ValueError):
            oldp = None
        if allow_drop:
            if oldp is not None and int(p.get("price") or 0) < oldp:
                ld = stamp
            if (p.get("coupon") and not op.get("coupon")) or (p.get("sale") and not op.get("sale")):
                ld = stamp
        p["first_seen"] = fs
        p["last_drop_at"] = ld
        p["sale_date"] = ld or fs


def snapshot_item(p: Dict[str, Any]) -> Dict[str, Any]:
    keys = (
        "asin",
        "title",
        "price",
        "points",
        "pct",
        "coupon",
        "coupon_amt",
        "sale",
        "prime",
        "seller",
        "rating",
        "has_detail",
        "image",
        "first_seen",
        "last_drop_at",
        "sale_date",
    )
    return {k: p.get(k) for k in keys}


def make_gone_record(asin: str, pi: Dict[str, Any], rate: float) -> Dict[str, Any]:
    price = int(pi.get("price") or 0)
    thumb_file = THUMBS_DIR / f"{asin}.jpg"
    return {
        "asin": asin,
        "title": pi.get("title") or "",
        "price": price,
        "krw": int(round(price * rate)),
        "points": pi.get("points"),
        "pct": pi.get("pct"),
        "coupon": pi.get("coupon"),
        "sale": pi.get("sale"),
        "prime": pi.get("prime"),
        "seller": pi.get("seller"),
        "rating": pi.get("rating"),
        "has_detail": bool(pi.get("has_detail")),
        "thumb": f"thumbs/{asin}.jpg" if thumb_file.exists() else None,
        "image": pi.get("image"),
        "url": DP_URL.format(asin=asin),
        "is_new": False,
        "old_price": price,
        "drop": 0,
        "rise": 0,
        "old_coupon": pi.get("coupon"),
        "old_sale": pi.get("sale"),
        "coupon_new": False,
        "changed_at": None,
    }


def min_expected(prev_count: int) -> int:
    """수집 개수 이상 감지 기준선 — 정상 목록의 절반 미만이면 레이아웃/차단 이상으로 본다."""
    half = max(1, int(prev_count * 0.5))
    return max(50, half) if prev_count >= 100 else half


def compute_counts(products: List[Dict[str, Any]], specials: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    prices = [p["price"] for p in products if p.get("price")]
    return {
        "total": len(products),
        "prime": sum(1 for p in products if p.get("prime") is True),
        "nonprime": sum(1 for p in products if p.get("prime") is False),
        "unknown_prime": sum(1 for p in products if p.get("prime") is None),
        "coupon": sum(1 for p in products if p.get("coupon")),
        "sale": sum(1 for p in products if p.get("sale")),
        "points": sum(1 for p in products if p.get("pct") is not None or p.get("points") is not None),
        "new": len(specials["new"]),
        "drops": len(specials["drops"]),
        "rises": len(specials["rises"]),
        "coupons": len(specials["coupons"]),
        "gone": len(specials["gone"]),
        "min_price": min(prices) if prices else 0,
        "max_price": max(prices) if prices else 0,
        "median_price": int(statistics.median(prices)) if prices else 0,
        "saleDateKnown": sum(1 for p in products if p.get("sale_date")),
    }


# ---------------------------------------------------------------------------
# 메인
# ---------------------------------------------------------------------------
def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="아마존 재팬 포터 가방 수집 → data.json")
    ap.add_argument("--max-search-pages", type=int, default=DEFAULT_MAX_SEARCH_PAGES)
    ap.add_argument("--limit-queries", type=int, default=0, help="앞에서 N개 검색어만 (테스트용)")
    ap.add_argument("--max-details", type=int, default=DEFAULT_MAX_DETAILS)
    ap.add_argument("--no-details", action="store_true")
    ap.add_argument("--max-thumbs", type=int, default=DEFAULT_MAX_THUMBS)
    ap.add_argument("--search-delay-min", type=float, default=DEFAULT_SEARCH_DELAY[0])
    ap.add_argument("--search-delay-max", type=float, default=DEFAULT_SEARCH_DELAY[1])
    ap.add_argument("--detail-delay-min", type=float, default=DEFAULT_DETAIL_DELAY[0])
    ap.add_argument("--detail-delay-max", type=float, default=DEFAULT_DETAIL_DELAY[1])
    ap.add_argument("--rate", type=float, default=None, help="환율 수동 지정(테스트용)")
    ap.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 요약만 출력")
    ap.add_argument("--verbose", action="store_true")
    return ap.parse_args(argv)


# ---------------------------------------------------------------------------
# 특이사항 '추가됨' 시각 (specials_updated_at)
# ---------------------------------------------------------------------------
SPECIAL_ADDED_CATS = ("new", "drops", "ups", "rises", "coupons")


def specials_added_keys(specials: Optional[Dict[str, Any]]) -> set:
    """'추가' 성격의 특이사항(신규·인하·인상·쿠폰) 항목 식별 키 집합. 품절(gone)은 제외."""
    keys = set()
    if not isinstance(specials, dict):
        return keys
    for cat in SPECIAL_ADDED_CATS:
        items = specials.get(cat)
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            ident = None
            for f in ("code", "id", "asin", "no", "goodsNo", "name"):
                if it.get(f) not in (None, ""):
                    ident = str(it.get(f))
                    break
            if ident is not None:
                keys.add(f"{cat}:{ident}")
    return keys


def specials_updated_at_for(
    specials: Dict[str, Any],
    old_data: Optional[Dict[str, Any]],
    prev_label_now: str,
    now: datetime,
) -> str:
    """특이사항 상단 '추가됨' 한 줄에 쓸 시각 (KST 'YYYY-MM-DD HH:MM KST').

    - 직전 data.json과 같은 전일 스냅샷 주기(prev_label 동일)에서 추가 특이사항 키가
      새로 생기지 않았으면 직전 specials_updated_at을 유지한다.
    - 새 항목(신규·추가 인하·인상·쿠폰)이 하나라도 새로 생기면 지금 수집 시각으로 갱신한다.
    - 추가 특이사항이 없으면 빈 문자열(화면에서 줄을 그리지 않음).
    """
    cur = specials_added_keys(specials)
    if not cur:
        return ""
    old = old_data if isinstance(old_data, dict) else {}
    same_cycle = str(old.get("prev_label") or "") == str(prev_label_now or "")
    old_keys = specials_added_keys(old.get("specials")) if same_cycle else set()
    prev_stamp = str(old.get("specials_updated_at") or "").strip() if same_cycle else ""
    stamp = now.astimezone(KST).strftime("%Y-%m-%d %H:%M KST")
    if cur - old_keys:
        return stamp
    return prev_stamp or stamp


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    now = now_kst()
    now_iso = now.isoformat(timespec="seconds")
    now_label = now.strftime("%Y-%m-%d %H:%M KST")

    THUMBS_DIR.mkdir(parents=True, exist_ok=True)
    prev_items, prev_meta = load_prev(PREV_PATH)
    prev_label = make_prev_label(prev_meta, now)

    old_data = {}
    if DATA_PATH.exists():
        try:
            old_data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            old_data = {}

    # ---- 환율 ----
    if args.rate:
        rate, rate_source = float(args.rate), "수동 지정"
    else:
        fallback_rate = float(old_data.get("rate") or prev_meta.get("rate") or 8.25)
        fallback_src = old_data.get("rate_source") or "이전 저장 환율"
        rate, rate_source = fetch_rate(fallback_rate, fallback_src)
    print(f"[rate] 1 JPY = {rate:.6f} KRW ({rate_source})", flush=True)

    session = make_session()
    fresh: Dict[str, Dict[str, Any]] = {}
    search_blocked = False
    warnings: List[str] = []
    queries = SEARCH_QUERIES[: args.limit_queries] if args.limit_queries > 0 else SEARCH_QUERIES
    pages_fetched = 0

    # ---- 1) 검색 목록 ----
    try:
        how = ensure_japan_location(session)
        print(f"[location] {how}", flush=True)
        for q in queries:
            q_new = 0
            for page in range(1, args.max_search_pages + 1):
                url = SEARCH_URL.format(query=quote(q)) + (f"&page={page}" if page > 1 else "")
                html = fetch_html(session, url, f"search p{page}")
                if html is None:
                    break
                pages_fetched += 1
                items = parse_search_page(html)
                if not items:
                    break
                new_on_page = 0
                for it in items:
                    a = it.get("asin")
                    if a and a not in fresh:
                        fresh[a] = it
                        new_on_page += 1
                        q_new += 1
                print(
                    f"[search] {q} p{page}: {len(items)}개 · 신규 {new_on_page} (누적 {len(fresh)})",
                    flush=True,
                )
                if page < args.max_search_pages:
                    time.sleep(random.uniform(args.search_delay_min, args.search_delay_max))
                if new_on_page == 0:
                    break
    except BlockedError as e:
        search_blocked = True
        warnings.append(f"검색 수집 중 차단 감지({e}) → 남은 요청 중단 · 이전 데이터 유지")
        print(f"[BLOCKED] search: {e} — 남은 요청 중단", flush=True)

    # ---- 2) 요시다 포터 가방만 ----
    bags: Dict[str, Optional[Dict[str, Any]]] = {}
    n_other = 0
    n_acc = 0
    for asin, it in fresh.items():
        t = (it.get("brand") or "") + " " + (it.get("title") or "")
        if OTHER_BRAND_RE.search(t):
            n_other += 1
            continue
        if not YOSHIDA_RE.search(t):
            n_other += 1
            continue
        if ACCESSORY_RE.search(t) and not BAGLIKE_RE.search(t):
            n_acc += 1
            continue
        if it.get("price") is None and asin not in prev_items:
            continue
        bags[asin] = it
    print(
        f"[filter] 검색 원본 {len(fresh)} → 포터 가방 {len(bags)} (소품 제외 {n_acc}, 타브랜드·비포터 제외 {n_other})",
        flush=True,
    )

    if not search_blocked and prev_items and len(bags) < min_expected(len(prev_items)):
        search_blocked = True
        warnings.append(
            f"수집 개수가 급감({len(prev_items)}→{len(bags)})해 이상 상황으로 판단 · 이전 데이터 유지"
        )
        print(f"[WARN] count anomaly: prev {len(prev_items)} → now {len(bags)}", flush=True)

    # 차단으로 검색이 끝나지 못했으면 못 본 상품은 이전 스냅샷 그대로 유지
    if search_blocked:
        for asin in prev_items:
            if asin not in bags:
                bags[asin] = None

    # ---- 3) 상세(제한된 개수만) ----
    details: Dict[str, Dict[str, Any]] = {}
    detail_blocked = False
    if not args.no_details and args.max_details > 0 and not search_blocked:
        fresh_bags = {a: c for a, c in bags.items() if c is not None}
        candidates = pick_detail_candidates(fresh_bags, prev_items, args.max_details)
        print(f"[detail] 후보 {len(candidates)}개 (최대 {args.max_details}개 조회)", flush=True)
        for i, asin in enumerate(candidates, 1):
            try:
                html = fetch_html(session, DP_URL.format(asin=asin), f"detail {asin}")
            except BlockedError as e:
                detail_blocked = True
                warnings.append(f"상세 조회 중 차단 감지({e}) → 남은 상세·썸네일 요청 중단")
                print(f"[BLOCKED] detail {asin}: {e} — 남은 요청 중단", flush=True)
                break
            if html:
                try:
                    det = parse_detail_html(asin, html)
                    if detail_is_valid(det):
                        details[asin] = det
                        if args.verbose:
                            print(f"  [detail {i}/{len(candidates)}] {asin} prime={det['prime_est']} seller={det['seller']!r} pct={det['pct']}", flush=True)
                except Exception as e:  # noqa: BLE001
                    print(f"  [detail parse error] {asin} {e!r}", file=sys.stderr, flush=True)
            if i < len(candidates):
                time.sleep(random.uniform(args.detail_delay_min, args.detail_delay_max))
        print(f"[detail] 확인 완료 {len(details)} / {len(candidates)}", flush=True)

    # ---- 4) 썸네일 (새 상품만, 제한) ----
    thumbs_saved = 0
    if not search_blocked and not detail_blocked and args.max_thumbs > 0:
        cards = [c for c in bags.values() if c is not None]
        thumbs_saved = download_thumbs(session, cards, args.max_thumbs)
        if thumbs_saved:
            print(f"[thumbs] 새 썸네일 {thumbs_saved}개 저장", flush=True)

    # ---- 5) 레코드 생성 + 특이사항 ----
    products: List[Dict[str, Any]] = []
    for asin, card in bags.items():
        rec = build_record(asin, card, prev_items.get(asin), details.get(asin), rate, now_iso)
        if rec:
            products.append(rec)
    partial = bool(search_blocked or detail_blocked)
    # 부분 수집(차단 폴백)은 이전 스냅샷 가격을 되살리므로 가격 변동(인하)으로 기록하지 않는다.
    apply_sale_tracking(products, old_data, now.strftime("%Y-%m-%d %H:%M"), allow_drop=not partial)
    products.sort(key=lambda p: (p["price"], p["asin"]))

    specials: Dict[str, List[Dict[str, Any]]] = {"new": [], "drops": [], "rises": [], "coupons": [], "gone": []}
    for p in products:
        if p["is_new"]:
            specials["new"].append(p)
        if p["drop"] > 0:
            specials["drops"].append(p)
        if p["rise"] > 0:
            specials["rises"].append(p)
        if p["coupon_new"]:
            specials["coupons"].append(p)
    if not search_blocked:
        current = {p["asin"] for p in products}
        for asin, pi in prev_items.items():
            if asin in current:
                continue
            specials["gone"].append(make_gone_record(asin, pi, rate))

    specials["new"].sort(key=lambda p: (p["price"], p["asin"]))
    specials["drops"].sort(key=lambda p: (-p["drop"], p["price"]))
    specials["rises"].sort(key=lambda p: (-p["rise"], p["price"]))
    specials["coupons"].sort(key=lambda p: (p["price"], p["asin"]))
    specials["gone"].sort(key=lambda p: (p["price"], p["asin"]))

    counts = compute_counts(products, specials)

    data = {
        "schema": 1,
        "generated_at": now_label,
        "generated_at_iso": now_iso,
        "date": now.strftime("%Y-%m-%d"),
        "weekday": WEEKDAY_KR[now.weekday()],
        "prev_captured_at": prev_meta.get("captured_at") or "",
        "prev_label": prev_label,
        "prev_count": len(prev_items),
        "rate": round(rate, 6),
        "rate_source": rate_source,
        "rate_fetched_at": now_iso,
        "partial": partial,
        "warning": " / ".join(warnings) if warnings else None,
        "source_note": "amazon.co.jp 비로그인(도쿄 100-0001 배송지·JPY) 검색 결과 · 요시다 포터 가방(소품·타브랜드 제외)",
        "counts": counts,
        "specials_updated_at": specials_updated_at_for(specials, old_data, prev_label, now),
        "specials": specials,
        "products": products,
    }

    print(
        "[summary] "
        + json.dumps(
            {
                "total": counts["total"],
                "prime": counts["prime"],
                "nonprime": counts["nonprime"],
                "unknown_prime": counts["unknown_prime"],
                "coupon": counts["coupon"],
                "sale": counts["sale"],
                "points": counts["points"],
                "new": counts["new"],
                "drops": counts["drops"],
                "rises": counts["rises"],
                "coupons": counts["coupons"],
                "gone": counts["gone"],
                "details_checked": len(details),
                "pages_fetched": pages_fetched,
                "partial": partial,
                "warning": data["warning"],
            },
            ensure_ascii=False,
        ),
        flush=True,
    )

    if args.dry_run:
        print("[dry-run] 파일을 쓰지 않았습니다.", flush=True)
        return 0

    DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"[write] {DATA_PATH.name} ({DATA_PATH.stat().st_size:,} bytes)", flush=True)

    if not search_blocked:
        prev_new = {
            "captured_at": now_label,
            "captured_at_iso": now_iso,
            "count": len(products),
            "items": {p["asin"]: snapshot_item(p) for p in products},
        }
        PREV_PATH.write_text(json.dumps(prev_new, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"[write] {PREV_PATH.name} ({len(products)}개 스냅샷 갱신)", flush=True)
    else:
        print("[skip] prev_day_snapshot.json 은 갱신하지 않았습니다 (부분 수집).", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
