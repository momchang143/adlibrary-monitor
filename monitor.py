"""
monitor.py - 매일 아침 도는 본체 (Apify 버전).

하는 일:
1. config의 경쟁사/우리 페이지를 KR 액티브 광고로 Apify 액터를 통해 긁는다.
2. data/state.json에 광고별 최초 발견일을 기록하고, 메타가 주는 실제 시작일로
   수명(longevity)을 계산한다.
3. 오늘의 diff(신규/중단/장수 소재, 페이지별 변형 수)를 data/diff_YYYY-MM-DD.json에 쓴다.

데이터 수집과 계산만 한다. 앵글 태깅·갭 분석·다이제스트는 클로드 코드가
CLAUDE.md 지시에 따라 diff 파일을 읽고 수행한다.

실행 (PowerShell):
    $env:APIFY_TOKEN="..."
    python monitor.py
"""
import os
import json
import datetime
from urllib.parse import quote

import requests

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
STATE_PATH = os.path.join(DATA, "state.json")
os.makedirs(DATA, exist_ok=True)


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def build_url(country, page_id=None, keyword=None):
    base = ("https://www.facebook.com/ads/library/?active_status=active"
            "&ad_type=all&country=" + country)
    if page_id:
        return base + "&view_all_page_id=" + str(page_id)
    return base + "&q=" + quote(keyword) + "&search_type=keyword_unordered"


def fetch_apify(actor, token, urls, count):
    """액터를 동기 실행하고 데이터셋 아이템을 바로 받는다.
    여러 URL을 한 번의 run에 묶어서 비용/시간을 아낀다."""
    endpoint = f"https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items"
    payload = {"urls": [{"url": u} for u in urls], "count": count}
    r = requests.post(endpoint, params={"token": token}, json=payload, timeout=300)
    if r.status_code >= 400:
        print("Apify 에러", r.status_code, r.text[:300])
        return []
    return r.json()


def normalize(rec):
    snap = rec.get("snapshot") or {}
    body = ((snap.get("body") or {}).get("text")) or ""
    return {
        "id": rec.get("ad_archive_id"),
        "page_name": rec.get("page_name") or snap.get("page_name"),
        "page_id": str(rec.get("page_id") or ""),
        "start_date": (rec.get("start_date_formatted") or "")[:10],
        "body": body,
        "title": snap.get("title"),
        "format": snap.get("display_format"),
        "cta": snap.get("cta_text"),
        "platforms": rec.get("publisher_platform") or [],
        "collation_count": rec.get("collation_count"),
        "ad_url": rec.get("ad_library_url"),
        "is_active": rec.get("is_active", True),
    }


def collect(actor, token, targets, country, count):
    """타깃 리스트(페이지/키워드)를 한 번에 긁어서 정규화한 광고 리스트 반환."""
    urls = []
    allowed_pages = set()
    for t in targets:
        if t.get("page_id"):
            urls.append(build_url(country, page_id=t["page_id"]))
            allowed_pages.add(str(t["page_id"]))
        else:
            urls.append(build_url(country, keyword=t["keyword"]))
    raw = fetch_apify(actor, token, urls, count)
    ads = [normalize(r) for r in raw if r.get("ad_archive_id")]
    # page_id로 지정한 타깃은 그 페이지 광고만 남겨 키워드 노이즈를 거른다.
    if allowed_pages:
        ads = [a for a in ads if (a["page_id"] in allowed_pages) or not a["page_id"]]
    return ads


def days_running(start_date, today):
    try:
        d0 = datetime.date.fromisoformat(start_date)
        return (datetime.date.fromisoformat(today) - d0).days
    except Exception:
        return 0


def update_state(state, ads, today):
    seen = set()
    for a in ads:
        aid = a["id"]
        if not aid:
            continue
        seen.add(aid)
        if aid not in state:
            state[aid] = {"first_seen": today, **a}
        state[aid]["last_seen"] = today
        state[aid]["is_active"] = True
    return seen


def yesterday(today):
    return (datetime.date.fromisoformat(today) - datetime.timedelta(days=1)).isoformat()


def build_diff(state, seen, today, winner_days, new_window_days):
    """무상태 안전 설계. long_running과 recently_launched는 메타의 실제 시작일로
    계산하므로 상태 누적이 필요 없다(클라우드 새 클론에서도 동작).
    new_today/stopped_today는 state.json이 유지될 때만 의미가 있다(로컬 실행)."""
    by_page = {}
    for aid, rec in state.items():
        page = rec.get("page_name") or "unknown"
        b = by_page.setdefault(page, {
            "active_count": 0, "recently_launched": [], "long_running": [],
            "new_today": [], "stopped_today": []
        })
        active = aid in seen
        if active:
            b["active_count"] += 1
            d = days_running(rec.get("start_date", ""), today)
            entry = {
                "id": aid,
                "days_running": d,
                "start_date": rec.get("start_date"),
                "title": rec.get("title"),
                "format": rec.get("format"),
                "variations": rec.get("collation_count"),
                "body": (rec.get("body") or "")[:200],
                "ad_url": rec.get("ad_url"),
            }
            if d <= new_window_days:
                b["recently_launched"].append(entry)
            if d >= winner_days:
                b["long_running"].append(entry)
            if rec.get("first_seen") == today:
                b["new_today"].append({"id": aid, "title": rec.get("title")})
        elif rec.get("last_seen") == yesterday(today):
            b["stopped_today"].append({"id": aid, "title": rec.get("title")})
    for p in by_page.values():
        p["long_running"].sort(key=lambda x: x["days_running"], reverse=True)
        p["recently_launched"].sort(key=lambda x: x["days_running"])
    return by_page


def main():
    token = os.environ.get("APIFY_TOKEN")
    if not token:
        raise SystemExit("APIFY_TOKEN 환경변수 필요")

    cfg = load_json(os.path.join(ROOT, "config.json"), {})
    today = datetime.date.today().isoformat()
    country = cfg.get("country", "KR")
    actor = cfg["apify_actor"]
    count = cfg.get("max_ads_per_query", 200)
    winner_days = cfg.get("winner_days", 14)
    new_window_days = cfg.get("new_window_days", 7)

    print("경쟁사 수집...")
    comp = collect(actor, token, cfg.get("competitors", []), country, count)
    print(f"  경쟁사 광고 {len(comp)}건")

    print("우리 소재 수집...")
    ours = collect(actor, token, cfg.get("self", []), country, count)
    print(f"  우리 광고 {len(ours)}건")

    with open(os.path.join(DATA, f"raw_{today}.json"), "w", encoding="utf-8") as f:
        json.dump({"competitors": comp, "ours": ours}, f, ensure_ascii=False, indent=2)

    state = load_json(STATE_PATH, {})
    seen = update_state(state, comp, today)
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

    out = {
        "date": today,
        "winner_threshold_days": winner_days,
        "new_window_days": new_window_days,
        "competitors_by_page": build_diff(state, seen, today, winner_days, new_window_days),
        "our_active_ads": [
            {"title": a.get("title"), "format": a.get("format"),
             "start": a.get("start_date"), "body": (a.get("body") or "")[:200]}
            for a in ours
        ],
    }
    diff_path = os.path.join(DATA, f"diff_{today}.json")
    with open(diff_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"\n완료. 클로드 코드가 읽을 파일: {diff_path}")


if __name__ == "__main__":
    main()
