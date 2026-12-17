#!/usr/bin/env python3
"""
Kiem tra xe moi tren Mioto moi ngay, khong ton token.

Cai dat (1 lan):
    pip install playwright
    playwright install chromium

Chay:
    python mioto_check.py              # chay an, in ket qua
    python mioto_check.py --headed     # mo trinh duyet de xem no bam gi (dung khi go loi)
    python mioto_check.py --dump-api   # luu moi phan hoi JSON vao ./api_dump/ de tim API that

Lan dau: de state.json (danh sach ngay 17/12/2026) canh file nay.
Moi lan chay: so voi state.json, in xe moi hoac "Khong co xe moi", roi ghi de state.json.
"""
import argparse, json, re, sys, time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

HERE = Path(__file__).resolve().parent
STATE = HERE / "state.json"
FEED = HERE / "new_cars.json"
PRICE_RE = re.compile(r"([\d.]+K)\s*/ngày")

# 15:00 11/02/2027 -> 15:00 18/02/2027 (gio VN), khu vuc TP.HCM
URL = ("https://www.mioto.vn/find/filter?startDate=1802332800000&endDate=1802937600000"
       "&address=TP.%20H%E1%BB%93%20Ch%C3%AD%20Minh&lat=10.7765028&lng=106.7010427")

# (ten hang tren trang, nhom, chi lay hybrid?, chi lay xe co ten khop)
BRANDS = [
    ("Mercedes", "mercedes", False, None),
    ("BMW", "bmw", False, None),
    ("Lynk", "lynkco", False, None),
    ("BYD", "byd", False, None),
    ("Morris Garages", "mg7", False, re.compile(r"\bMG\s*7\b", re.I)),
    ("Honda", "hybrid", True, None),
    ("Geely", "hybrid", True, None),
]

# Du phong khi khong bam duoc bo loc "Xang & dien": nhan dien hybrid qua ten/the xe
HYBRID_RE = re.compile(r"HEV|HYBRID|EM-?I|EM-?P|PHEV|XĂNG\s*&\s*ĐIỆN|XANG\s*&\s*DIEN", re.I)
ID_RE = re.compile(r"/car/[^/]+/([A-Z0-9]{6})")


def apply_hybrid_filter(page) -> bool:
    """Thu bat bo loc Nhien lieu = Xang & dien. Tra ve True neu chac chan da bat."""
    opt = page.get_by_text(re.compile(r"Xăng\s*&\s*điện", re.I)).first
    if not opt.is_visible():
        # mo bang bo loc (nut o goc phai thanh tim kiem)
        for cand in [
            page.get_by_role("button", name=re.compile("lọc|filter", re.I)),
            page.get_by_text(re.compile(r"^Bộ lọc$|^Nhiên liệu$", re.I)),
            page.locator("[class*='filter'] svg, [class*='filter-icon'], [class*='btn-filter']"),
        ]:
            try:
                cand.first.click(timeout=2000)
                page.wait_for_timeout(800)
                if opt.is_visible():
                    break
            except Exception:
                pass
    try:
        opt.click(timeout=3000)
        page.get_by_text(re.compile(r"^Tìm xe$")).first.click(timeout=3000)
        page.wait_for_timeout(2500)
        return True
    except Exception:
        return False


def apply_brand(page, brand: str):
    page.get_by_text(re.compile(r"^Hãng xe")).first.click(timeout=8000)
    page.wait_for_timeout(1000)
    page.get_by_text(re.compile(rf"^{re.escape(brand)}", re.I)).last.click(timeout=8000)
    page.wait_for_timeout(2500)
    # dong hop thoai neu con mo
    page.keyboard.press("Escape")
    for sel in ["[aria-label*='close' i]", "button:has-text('×')", ".close", "[class*='close']"]:
        try:
            el = page.locator(sel).first
            if el.is_visible():
                el.click(timeout=1000)
                break
        except Exception:
            pass
    page.wait_for_timeout(800)


def load_all(page):
    """Ke den the cuoi de trang tai them 20 xe, lap den khi so xe khong tang."""
    last, still = -1, 0
    while still < 3:
        links = page.locator("a[href*='/car/']")
        n = links.count()
        if n == last:
            still += 1
        else:
            still = 0
            last = n
        if n:
            try:
                links.nth(n - 1).scroll_into_view_if_needed(timeout=3000)
                links.nth(n - 1).hover(timeout=3000)
            except Exception:
                pass
        page.mouse.wheel(0, 4000)
        page.wait_for_timeout(1500)


def collect(page):
    cars = {}
    for a in page.locator("a[href*='/car/']").all():
        href = a.get_attribute("href") or ""
        m = ID_RE.search(href)
        if not m:
            continue
        text = " ".join((a.inner_text() or "").split())
        cars[m.group(1)] = {"text": text[:200], "url": "https://www.mioto.vn" + href.split("?")[0]}
    return cars


def run(headed: bool, dump_api: bool):
    found, warnings = {}, []
    dump_dir = HERE / "api_dump"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headed)
        ctx = browser.new_context(locale="vi-VN", timezone_id="Asia/Ho_Chi_Minh",
                                  viewport={"width": 1366, "height": 900})
        if dump_api:
            dump_dir.mkdir(exist_ok=True)
            k = [0]

            def on_resp(r):
                if "json" in (r.headers.get("content-type") or ""):
                    try:
                        body = r.text()
                    except Exception:
                        return
                    k[0] += 1
                    (dump_dir / f"{k[0]:03d}.txt").write_text(
                        f"{r.request.method} {r.url}\n\n{body[:200000]}", encoding="utf-8")
            ctx.on("response", on_resp)

        page = ctx.new_page()
        for brand, group, hybrid_only, name_re in BRANDS:
            try:
                page.goto(URL, wait_until="networkidle", timeout=60000)
            except PWTimeout:
                pass
            page.wait_for_timeout(2000)
            filtered = False
            if hybrid_only:
                filtered = apply_hybrid_filter(page)
                if not filtered:
                    warnings.append(f"{brand}: khong bat duoc bo loc Xang & dien, loc theo ten xe")
            try:
                apply_brand(page, brand)
            except Exception as e:
                warnings.append(f"{brand}: khong chon duoc hang ({e.__class__.__name__})")
                dbg = HERE / "debug"; dbg.mkdir(exist_ok=True)
                try:
                    (dbg / f"brand_{brand}.txt").write_text(page.inner_text("body")[:30000], encoding="utf-8")
                except Exception:
                    pass
                continue
            load_all(page)
            cars = collect(page)
            if not cars:
                warnings.append(f"{brand}: 0 xe, co the trang da doi giao dien")
            for cid, c in cars.items():
                if hybrid_only and not filtered and not HYBRID_RE.search(c["text"]):
                    continue
                if name_re and not name_re.search(c["text"]):
                    continue
                c["group"] = group
                found[cid] = c
        browser.close()
    return found, warnings


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--dump-api", action="store_true")
    args = ap.parse_args()

    old = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"cars": {}}
    found, warnings = run(args.headed, args.dump_api)

    for w in warnings:
        print("CANH BAO:", w, file=sys.stderr)
    if not found:
        print("LOI: khong doc duoc xe nao, giu nguyen state.json", file=sys.stderr)
        sys.exit(2)

    # Nhom moi them (chua co trong state): lan dau chi lap danh sach goc, khong bao "moi"
    old_groups = {c.get("group") for c in old["cars"].values()}
    seeded = [i for i in found if i not in old["cars"] and found[i]["group"] not in old_groups]
    if seeded:
        from collections import Counter
        cnt = Counter(found[i]["group"] for i in seeded)
        print("Lap danh sach goc cho nhom moi:", ", ".join(f"{g} {n} xe" for g, n in cnt.items()))
    new_ids = [i for i in found if i not in old["cars"] and i not in seeded]
    if new_ids:
        print(f"Co {len(new_ids)} xe moi:")
        for i in new_ids:
            c = found[i]
            print(f"- [{c['group']}] {c['text']}\n  {c['url']}")
    else:
        print("Khong co xe moi")

    # Tep cong khai: xe moi trong 7 ngay gan nhat, moi xe kem thoi diem phat hien (UTC)
    now = datetime.now(timezone.utc)
    feed = json.loads(FEED.read_text(encoding="utf-8")) if FEED.exists() else {"new_cars": []}
    for i in new_ids:
        c = found[i]
        pm = PRICE_RE.findall(c["text"])
        feed["new_cars"].append({"found_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "id": i,
                                 "group": c["group"], "price_per_day": pm[-1] if pm else None,
                                 "text": c["text"], "url": c["url"]})
    cutoff = (now - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    feed["new_cars"] = [x for x in feed["new_cars"] if x["found_at"] >= cutoff]
    feed["updated_at"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    FEED.write_text(json.dumps({"updated_at": feed["updated_at"], "new_cars": feed["new_cars"]},
                               ensure_ascii=False, indent=1), encoding="utf-8")

    # Gop: giu ca xe cu (xe co the tam an roi hien lai, khong bao lai la "moi")
    merged = dict(old["cars"])
    for i, c in found.items():
        merged[i] = {**merged.get(i, {}), **c, "last_seen": date.today().isoformat()}
    STATE.write_text(json.dumps({"date": date.today().isoformat(), "cars": merged},
                                ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
