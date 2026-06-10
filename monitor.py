"""
monitor.py v2 - 하이브리드 수집 + 크리에이티브(이미지/영상) 다운로드.

수집 대상:
1. config의 고정 경쟁사(page_id/keyword)
2. 실행 인자로 넘어온 키워드(클로드가 전략에 맞춰 매번 생성). 없으면 config의 seed_keywords.

각 광고에서 문구, 시작일(수명), 변형 수와 함께 실제 이미지/영상 URL을 뽑고,
data/media/ 에 다운로드한다(루틴이 Drive 업로드 + Slack 미리보기에 사용).

출력은 data/diff_<날짜>.json:
- creatives: 소재 평면 리스트(소스/문구/수명/포맷/미디어 경로/URL)
- our_active_ads: 우리 소재

실행:
    python monitor.py                         # 고정 경쟁사 + seed_keywords
    python monitor.py "꽃차" "카페 신메뉴"      # 고정 경쟁사 + 넘긴 키워드
"""
import os
import sys
import json
import datetime
from urllib.parse import quote

import requests

ROOT = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(ROOT, "data")
MEDIA = os.path.join(DATA, "media")
os.makedirs(MEDIA, exist_ok=True)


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
    endpoint = f"https://api.apify.com/v2/acts/{actor}/run-sync-get-dataset-items"
    payload = {"urls": [{"url": u} for u in urls], "count": count}
    r = requests.post(endpoint, params={"token": token}, json=payload, timeout=300)
    if r.status_code >= 400:
        print("Apify 에러", r.status_code, r.text[:300])
        return []
    return r.json()


def normalize(rec, source):
    snap = rec.get("snapshot") or {}
    body = ((snap.get("body") or {}).get("text")) or ""
    images = snap.get("images") or []
    videos = snap.get("videos") or []
    image_url = ""
    if images:
        image_url = images[0].get("original_image_url") or images[0].get("resized_image_url") or ""
    video_url = ""
    preview_url = ""
    if videos:
        video_url = videos[0].get("video_sd_url") or videos[0].get("video_hd_url") or ""
        preview_url = videos[0].get("video_preview_image_url") or ""
    return {
        "id": rec.get("ad_archive_id"),
        "source": source,
        "page_name": rec.get("page_name") or snap.get("page_name"),
        "page_id": str(rec.get("page_id") or ""),
        "start_date": (rec.get("start_date_formatted") or "")[:10],
        "title": snap.get("title"),
        "body": body,
        "format": snap.get("display_format"),
        "cta": snap.get("cta_text"),
        "variations": rec.get("collation_count"),
        "ad_url": rec.get("ad_library_url"),
        "image_url": image_url,
        "video_url": video_url,
        "preview_url": preview_url,
        "image_path": None,
        "video_path": None,
        "preview_path": None,
    }


def download(url, path):
    """베스트 에포트. 실패하면 None 반환(만료/차단 URL이어도 죽지 않게)."""
    if not url:
        return None
    try:
        r = requests.get(url, timeout=60)
        if r.status_code == 200 and r.content:
            with open(path, "wb") as f:
                f.write(r.content)
            return path
    except Exception as e:
        print("  미디어 다운로드 실패:", str(e)[:80])
    return None


def download_media(ad):
    aid = ad["id"]
    if ad["image_url"]:
        ad["image_path"] = download(ad["image_url"], os.path.join(MEDIA, f"{aid}.jpg"))
    if ad["preview_url"]:
        ad["preview_path"] = download(ad["preview_url"], os.path.join(MEDIA, f"{aid}_thumb.jpg"))
    if ad["video_url"]:
        ad["video_path"] = download(ad["video_url"], os.path.join(MEDIA, f"{aid}.mp4"))
    return ad


def collect(actor, token, country, count, page_targets=None, keyword_targets=None):
    """page_targets: [{name,page_id}] (그 페이지만 남김). keyword_targets: [str] (발굴, 필터 없음)."""
    urls = []
    allowed_pages = set()
    if page_targets:
        for t in page_targets:
            if t.get("page_id"):
                urls.append(build_url(country, page_id=t["page_id"]))
                allowed_pages.add(str(t["page_id"]))
            elif t.get("keyword"):
                urls.append(build_url(country, keyword=t["keyword"]))
    if keyword_targets:
        for k in keyword_targets:
            urls.append(build_url(country, keyword=k))
    if not urls:
        return []
    raw = fetch_apify(actor, token, urls, count)
    src = "competitor" if page_targets else "keyword"
    ads = [normalize(r, src) for r in raw if r.get("ad_archive_id")]
    if allowed_pages:
        ads = [a for a in ads if (a["page_id"] in allowed_pages) or not a["page_id"]]
    return ads


def days_running(start_date, today):
    try:
        d0 = datetime.date.fromisoformat(start_date)
        return (datetime.date.fromisoformat(today) - d0).days
    except Exception:
        return 0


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

    keywords = sys.argv[1:] or cfg.get("seed_keywords", [])

    print("고정 경쟁사 수집...")
    comp = collect(actor, token, country, count, page_targets=cfg.get("competitors", []))
    print(f"  {len(comp)}건")

    print(f"키워드 발굴 수집... {keywords}")
    disc = collect(actor, token, country, count, keyword_targets=keywords)
    print(f"  {len(disc)}건")

    print("우리 소재 수집...")
    ours = collect(actor, token, country, count, page_targets=cfg.get("self", []))
    print(f"  {len(ours)}건")

    # 경쟁사 우선으로 병합 + id 중복 제거
    merged = {}
    for a in comp + disc:
        if a["id"] and a["id"] not in merged:
            merged[a["id"]] = a

    print(f"미디어 다운로드... ({len(merged)}건)")
    creatives = []
    for a in merged.values():
        download_media(a)
        a["days_running"] = days_running(a["start_date"], today)
        a["is_recent"] = a["days_running"] <= new_window_days
        a["is_winner"] = a["days_running"] >= winner_days
        creatives.append(a)
    creatives.sort(key=lambda x: x["days_running"], reverse=True)

    out = {
        "date": today,
        "winner_days": winner_days,
        "new_window_days": new_window_days,
        "keywords_used": keywords,
        "creatives": creatives,
        "our_active_ads": [
            {"title": a.get("title"), "format": a.get("format"),
             "start": a.get("start_date"), "body": (a.get("body") or "")[:200]}
            for a in ours
        ],
    }
    with open(os.path.join(DATA, f"diff_{today}.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"\n완료. creatives {len(creatives)}건, 미디어는 {MEDIA}, "
          f"분석용 파일은 data/diff_{today}.json")


if __name__ == "__main__":
    main()
