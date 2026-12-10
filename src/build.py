"""정적 사이트 생성: data/ → dist/

사용: python src/build.py   (환경변수 BASE_URL=/repo-name, SITE_URL=https://... 선택)

인물(의원·정부 인사) 중심 구조:
  /meetings/{id}   회의별 발언 원문 (검색 대상)
  /members/{slug}  의원별 발언 타임라인 + 본인 질의/답변 영상 클립
  /officials/{slug} 정부·기관 인사별 답변 타임라인
  /bills/{slug}    2개 이상 회의에서 논의되었거나 직접 발언이 있는 법안만
원칙: 사실(발언 원문·날짜·영상) 나열만 한다. 순위·점수·평가 없음.
"""
import hashlib
import json
import os
import re
import shutil
import unicodedata
from urllib.parse import quote
from collections import Counter, defaultdict
from itertools import groupby

from jinja2 import Environment, FileSystemLoader, select_autoescape

from common import REF, ROOT
from db import load_all

DIST = ROOT / "dist"
BASE = os.environ.get("BASE_URL", "").rstrip("/")
# 우선순위: SITE_URL 환경변수 > 기본 배포 주소(커스텀 도메인을 쓰면 SITE_URL로 덮어쓰기)
DEFAULT_SITE_URL = "https://assembly-speech-archive-seven.vercel.app"
SITE_URL = (os.environ.get("SITE_URL") or ("" if os.environ.get("NO_SITE_URL") else DEFAULT_SITE_URL)).rstrip("/")
SITE = {"name": "국회 발언 아카이브", "desc": "국회의원·장관의 회의 발언을 시간순으로 찾고 해당 영상으로 바로 이동"}
TAIL_RE = re.compile(r"제\d+차\s+(.+?)\s*(?:\(|$)")
# 법률명 자동 추출: '~법', '~법률' (일반 단어 '방법/불법' 등 제외)
LAW_RE = re.compile(r"([가-힣]{2,20}?(?:법|법률))(?![가-힣])")
LAW_STOP = {"방법", "불법", "위법", "적법", "합법", "편법", "탈법", "무법", "수법", "기법", "문법", "입법", "사법", "행법",
            "해결방법", "처리방법", "하는방법", "다른방법", "어떤방법", "그방법", "이방법", "민법"}
MIN_LAW_MENTIONS = 3


HANJA_RE = re.compile(r"[一-鿿㐀-䶿豈-﫿]")


SUGGEST_STOP = {"현행법", "특별법", "관련법", "개정법", "해당법", "기본법", "이법", "본법", "동법", "각법", "신법", "구법", "타법",
                "모법", "시행법", "개별법", "일반법", "개정안법", "제정법", "법", "근거법", "상위법", "하위법", "별도법", "원칙법", "진흥법", "지원법", "관리법", "보호법", "촉진법", "육성법"}
DEFAULT_SUGGEST = ["예산안", "국정감사", "조세특례제한법", "추경"]


def trending_keywords(loaded, want=5, min_speeches=2, max_days=5):
    """추천 검색어: 회의록이 반영된 가장 최근 날짜의 발언에서 가장 많이 언급된 법률명.
    부족하면 직전 날짜로 넓혀 채운다. 평가·순위가 아니라 '언급된 발언 수' 사실만 사용. (키워드, 기준일) 반환"""
    by_date = defaultdict(list)
    for m in loaded:
        if m.get("speeches"):
            by_date[m["date"]].append(m)
    dates = sorted(by_date, reverse=True)[:max_days]
    if not dates:
        return DEFAULT_SUGGEST, ""
    picked, base_date = [], dates[0]
    for d in dates:
        cnt = Counter()
        for m in by_date[d]:
            for sp in m["speeches"]:
                for law in set(LAW_RE.findall(sp["text"])):
                    if law not in LAW_STOP and law not in SUGGEST_STOP and len(law) >= 3:
                        cnt[law] += 1
        for law, n in cnt.most_common():
            if n >= min_speeches and law not in picked:
                picked.append(law)
            if len(picked) >= want:
                break
        if len(picked) >= want:
            break
    return (picked or DEFAULT_SUGGEST), base_date


def make_name_fixer():
    """회의록에 한자로 표기된 의원 이름을 한글로 바꾼다(공식 의원 명단 기준, 지역구로 동명이인 구분)."""
    path = REF / "members.json"
    if not path.exists():
        print("경고: data/ref/members.json 없음 — 한자 이름을 변환하지 못합니다(fetch.py 실행 필요)")
        return lambda name, area: name
    ref = json.loads(path.read_text(encoding="utf-8"))
    nk = lambda t: unicodedata.normalize("NFKC", t)  # 호환용 한자(U+F9xx 등)를 표준 한자로 통일  # noqa: E731
    by_area = {(nk(r["hj"]), r["area"]): r["hg"] for r in ref["current"] if r["hj"]}
    by_hj = defaultdict(set)
    for r in ref["current"] + ref["all"]:
        if r["hj"]:
            by_hj[nk(r["hj"])].add(r["hg"])
    unresolved = set()

    def fix(name: str, area: str) -> str:
        if not HANJA_RE.search(name):
            return name
        key = nk(name)
        if (key, area) in by_area:
            return by_area[(key, area)]
        if len(by_hj.get(key, ())) == 1:
            return next(iter(by_hj[key]))
        unresolved.add(name)
        return name

    fix.unresolved = unresolved
    return fix


def short_title(t: str) -> str:
    t = re.sub(r"^제\d+대\s*", "", t)
    return re.sub(r"\s*\(\d{4}년.*?\)\s*$", "", t)


def safe(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "-", s).strip("-")


def norm_tail(t: str) -> str:
    """위원회명 표기 차이 정규화: '국회본회의'='본회의', 뒤따르는 ', 무제한토론' 등 제거."""
    t = re.sub(r",.*$", "", t).strip()
    return "본회의" if t == "국회본회의" else t


def match_clips(meeting: dict, clips: list[dict]) -> list[dict]:
    """같은 날짜·회·차이고 위원회명이 완전히 같은 클립만 연결(오연결 방지)."""
    tail = TAIL_RE.search(meeting["title"])
    if not tail:
        return []
    out = []
    for c in clips:
        ct = TAIL_RE.search(c["title"])
        if (
            ct
            and c["date"] == meeting["date"]
            and c["session"] == meeting.get("session")
            and c["round"] == meeting.get("round")
            and norm_tail(ct.group(1)) == norm_tail(tail.group(1))
        ):
            out.append(c)
    return out


def clip_role(persons: str, name: str):
    """클립 발언자 문자열('정태호 위원(…) 질의 / 권오을 장관(…) 답변')에서 name의 역할을 찾는다."""
    for seg in persons.split(" / "):
        seg = seg.strip()
        if seg.startswith(name + " "):
            m = re.search(r"\)\s*(\S+)$", seg) or re.search(r"(\S+)$", seg)
            return m.group(1) if m else ""
    return None


def main() -> None:
    meetings, clips, vod = load_all()  # data/db/*.db (SQLite, 월별)

    # 1) 발언이 있는 회의만 사용 (한자로 표기된 의원 이름은 한글로 변환)
    fix_name = make_name_fixer()
    loaded = []
    for m in meetings:
        if not m["speeches"]:
            continue
        for sp in m["speeches"]:
            sp["name"] = fix_name(sp["name"], sp["area"])
        m["n_speeches"] = len(m["speeches"])
        m["short_title"] = short_title(m["title"])
        m["clips"] = match_clips(m, clips)
        loaded.append(m)

    # 1.5) 회의록 대기 중인 회의: 영상 목록에는 있으나 회의록 본문이 아직 없는 회의
    have = set()
    for m in loaded:
        x = re.search(r"제(\d+)회 제(\d+)차\s+(.+?)\s*\(", m["title"])
        if x:
            have.add((m["date"], x.group(1), str(int(x.group(2))), norm_tail(x.group(3))))
    pending = []
    for v in vod:
        x = re.search(r"제(\d+)회.*?제(\d+)차\s+(.+?)\s*$", v["name"])
        if not x:
            continue
        sess, rnd, tail = x.group(1), str(int(x.group(2))), x.group(3)
        if (v["date"], sess, rnd, norm_tail(tail)) in have:
            continue
        pm = {"title": v["name"], "date": v["date"], "session": sess, "round": rnd}
        pm["clips"] = match_clips(pm, clips)
        pm.update(
            id=f"v-{v['date']}-{sess}-{rnd}-{safe(norm_tail(tail))}",
            short_title=f"제{sess}회 제{rnd}차 {tail}",
            kind="회의록 대기 중",
            time=v["time"],
            vod_url=v["url"],
            n_speeches=0,
            agenda=[],
            pending=True,
        )
        pending.append(pm)

    # 2) 인물 구분(의원: 이름+지역구 / 정부 인사: 이름+직함) 및 슬러그
    keys = sorted({(s["is_member"], s["name"], s["area"] if s["is_member"] else s["position"])
                   for m in loaded for s in m["speeches"]})
    homonym = Counter((k[0], k[1]) for k in keys)
    slug_of = {}
    for k in keys:
        is_mem, name, extra = k
        slug_of[k] = safe(name) if (is_mem and homonym[(is_mem, name)] == 1) else safe(f"{name}-{extra}")
    people: dict[tuple, dict] = {}
    for m in loaded:
        for s in m["speeches"]:
            k = (s["is_member"], s["name"], s["area"] if s["is_member"] else s["position"])
            s["slug"] = slug_of[k]
            s["href"] = f"{'members' if s['is_member'] else 'officials'}/{s['slug']}.html"
            who = people.setdefault(
                k,
                {"slug": s["slug"], "name": s["name"], "is_member": s["is_member"], "area": s["area"],
                 "position": s["position"], "total": 0, "by_m": {}, "laws": Counter()},
            )
            who["total"] += 1
            who["by_m"].setdefault(m["id"], {"m": m, "speeches": []})["speeches"].append(s)
            for law in LAW_RE.findall(s["text"]):
                if law not in LAW_STOP and len(law) >= 3:
                    who["laws"][law] += 1
    # 회의록 대기 중(영상만 있는) 회의: 클립 발언자 이름이 같고 그 이름의 인물이 한 명뿐일 때만 타임라인에 넣는다(동명이인 오연결 방지)
    name_count = Counter(w["name"] for w in people.values())
    pend_rows = defaultdict(list)
    for pm in pending:
        names = {seg.strip().split(" ")[0] for c in pm["clips"] for seg in c["persons"].split(" / ") if seg.strip()}
        for nm in names:
            if name_count.get(nm) == 1:
                pend_rows[nm].append({"m": pm, "speeches": []})
    for who in people.values():
        rows = sorted(list(who["by_m"].values()) + pend_rows.get(who["name"], []),
                      key=lambda r: (r["m"]["date"], str(r["m"]["id"])), reverse=True)
        for r in rows:
            r["month"] = r["m"]["date"][:7]
            r["clips"] = [
                {**c, "role": role}
                for c in r["m"]["clips"]
                if (role := clip_role(c["persons"], who["name"])) is not None
            ]
            r["excerpts"] = [s for s in r["speeches"] if len(s["text"]) >= 50][:2] or r["speeches"][:1]
        rows = [r for r in rows if r["speeches"] or r["clips"]]  # 대기 회의 중 이 인물의 클립이 없는 행은 제외
        who["n_pending"] = sum(1 for r in rows if not r["speeches"])
        who["rows"] = rows
        who["n_meetings"] = len(rows)
        who["first"], who["last"] = rows[-1]["m"]["date"], rows[0]["m"]["date"]
        who["committees"] = Counter(r["m"].get("committee") for r in rows if r["m"].get("committee")).most_common(6)
        who["top_laws"] = [(l, c) for l, c in who["laws"].most_common(10) if c >= MIN_LAW_MENTIONS]
        who["n_clips"] = sum(len(r["clips"]) for r in rows)

    # 3) 법안 허브 (직접 발언이 확인되거나 2개 이상 회의에서 논의된 법안만 페이지 생성)
    bills: dict[str, dict] = {}
    for m in loaded:
        items = sorted(m["items"], key=lambda i: i["n"])
        pos = {it["n"]: k for k, it in enumerate(items)}

        def owner(n: int, items=items, pos=pos):
            k = pos.get(n)
            if k is None:
                return None
            if items[k]["bill_id"]:
                return n
            for q in range(k - 1, -1, -1):
                if items[q]["bill_id"] and items[q]["level"] < items[k]["level"]:
                    return items[q]["n"]
            return None

        direct = defaultdict(list)
        for s in m["speeches"]:
            if s["item"]:
                o = owner(s["item"])
                if o:
                    direct[o].append(s)
        # 발언 태그는 일괄 상정 묶음의 마지막 안건에만 붙으므로, 묶음 전체를 '추정'으로 표시한다.
        resolved, run = [], []
        for it in (i for i in items if i["bill_id"]):
            run.append(it)
            if direct.get(it["n"]):
                for r in run:
                    resolved.append((r, direct[it["n"]], len(run) > 1, len(run)))
                run = []
        resolved += [(r, [], False, 1) for r in run]
        for it, spk, inferred, batch in resolved:
            b = bills.setdefault(it["bill_id"], {"id": it["bill_id"], "url": it["url"], "title": "", "appear": []})
            title = re.sub(r"^\s*\d+\.\s*", "", it["label"])
            if len(title) > len(b["title"]):
                b["title"] = title
            b["appear"].append({"m": m, "speeches": spk, "inferred": inferred, "batch": batch})
    for b in bills.values():
        b["appear"].sort(key=lambda a: (a["m"]["date"], a["m"]["id"]))
        b["n_direct"] = sum(len(a["speeches"]) for a in b["appear"] if not a["inferred"])
        b["n_batch"] = sum(len(a["speeches"]) for a in b["appear"] if a["inferred"])
        b["n_meetings"] = len(b["appear"])
        b["slug"] = re.sub(r"[^A-Za-z0-9_]", "", b["id"])
        b["last"] = b["appear"][-1]["m"]["date"]
        b["page"] = b["n_meetings"] >= 2 or b["n_direct"] > 0
    for m in loaded:
        for it in m["items"]:
            it["slug"] = bills[it["bill_id"]]["slug"] if it["bill_id"] and bills[it["bill_id"]]["page"] else None

    # 4) 렌더링
    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape(["html"]))
    asset_v = hashlib.sha1(
        b"".join((ROOT / "static" / f).read_bytes() for f in ("style.css", "app.js"))
    ).hexdigest()[:8]  # 내용이 바뀌면 URL이 바뀌어 브라우저 캐시가 자동으로 갱신된다
    ctx = dict(site=SITE, base=BASE, site_url=SITE_URL, asset_v=asset_v)
    if DIST.exists():
        shutil.rmtree(DIST)
    for d in ("meetings", "members", "officials", "bills", "archive"):
        (DIST / d).mkdir(parents=True)
    shutil.copy(ROOT / "static" / "style.css", DIST / "style.css")
    shutil.copy(ROOT / "static" / "app.js", DIST / "app.js")

    def write(path, tpl, **kw):
        url_path = "/" + path
        url_path = url_path[: -len("index.html")] if url_path.endswith("/index.html") else url_path
        (DIST / path).write_text(env.get_template(tpl).render(**ctx, path=url_path, **kw), encoding="utf-8")

    for m in loaded:  # 회의 페이지의 '발언자별 보기' 목록(가나다순, 순위 아님)
        m["speakers"] = sorted(Counter(sp["name"] for sp in m["speeches"]).items())

    for m in loaded:
        write(f"meetings/{m['id']}.html", "meeting.html", m=m)
    for pm in pending:
        write(f"meetings/{pm['id']}.html", "meeting_pending.html", m=pm)
    for who in people.values():
        write(f"{'members' if who['is_member'] else 'officials'}/{who['slug']}.html", "person.html", p=who)
    bpages = [b for b in bills.values() if b["page"]]
    for b in bpages:
        write(f"bills/{b['slug']}.html", "bill.html", b=b)
    bpages.sort(key=lambda b: (b["last"], b["n_direct"]), reverse=True)
    write("bills/index.html", "bills.html", bills=bpages)
    mem = sorted((p for p in people.values() if p["is_member"]), key=lambda x: x["name"])
    off = sorted((p for p in people.values() if not p["is_member"]), key=lambda x: (x["name"], x["position"]))
    write("members/index.html", "people.html", people=mem, title="의원별 발언", kind="members",
          lead=f"수록된 회의에서 발언 기록이 있는 국회의원 {len(mem)}명 (가나다순)")
    write("officials/index.html", "people.html", people=off, title="정부·기관 인사별 답변", kind="officials",
          lead=f"수록된 회의에서 답변·발언 기록이 있는 정부·기관 인사 {len(off)}명 (가나다순)")
    allm = sorted(pending + loaded, key=lambda m: m["date"], reverse=True)  # 안정 정렬: 같은 날은 대기 회의가 먼저
    stats = {"meetings": len(loaded), "speeches": sum(m["n_speeches"] for m in loaded), "members": len(mem),
             "clips": sum(len(m["clips"]) for m in loaded), "pending": len(pending)}

    def by_day(items):
        return [(d, list(g)) for d, g in groupby(items, key=lambda m: m["date"])]

    # 홈에는 최근 회의만(약 30건, 날짜 경계로 자름), 전체는 월별 아카이브로 연결
    recent, n = [], 0
    for d, g in by_day(allm):
        recent.append((d, g))
        n += len(g)
        if n >= 30:
            break
    month_items = defaultdict(list)
    for m in allm:
        month_items[m["date"][:7]].append(m)
    months = sorted(((mo, len(v)) for mo, v in month_items.items()), reverse=True)
    for mo, v in month_items.items():
        write(f"archive/{mo}.html", "archive.html", month=mo, count=len(v), days=by_day(v))
    write("archive/index.html", "archive_index.html", months=months)
    suggest, suggest_date = trending_keywords(loaded)
    write("index.html", "index.html", days=recent, stats=stats, months=months, suggest=suggest, suggest_date=suggest_date)
    write("search.html", "search.html")
    write("404.html", "404.html")
    write("about.html", "about.html")

    # 5) SEO: robots + sitemap
    (DIST / "robots.txt").write_text(
        "User-agent: *\nAllow: /\n" + (f"Sitemap: {SITE_URL}{BASE}/sitemap.xml\n" if SITE_URL else ""), encoding="utf-8")
    if SITE_URL:
        entries = [("/", loaded[0]["date"] if loaded else None), ("/members/", None), ("/officials/", None),
                   ("/bills/", None), ("/archive/", None), ("/about.html", None)]
        entries += [(f"/archive/{mo}.html", max(m["date"] for m in v)) for mo, v in month_items.items()]
        entries += [(f"/meetings/{m['id']}.html", m["date"]) for m in loaded]
        entries += [(f"/members/{p['slug']}.html", p["last"]) for p in mem]
        entries += [(f"/officials/{p['slug']}.html", p["last"]) for p in off]
        entries += [(f"/bills/{b['slug']}.html", b["last"]) for b in bpages]
        xml = "".join(
            f"<url><loc>{SITE_URL}{BASE}{quote(u)}</loc>" + (f"<lastmod>{d}</lastmod>" if d else "") + "</url>"
            for u, d in entries
        )
        (DIST / "sitemap.xml").write_text(
            f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{xml}</urlset>',
            encoding="utf-8")
    left = getattr(fix_name, "unresolved", set())
    if left:
        print("경고: 한글로 변환하지 못한 이름:", ", ".join(sorted(left)))
    print(f"완료: 회의 {len(loaded)}, 발언 {stats['speeches']}, 의원 {len(mem)}, 정부·기관 {len(off)}, "
          f"법안 페이지 {len(bpages)}/{len(bills)}, 회의록 대기 {len(pending)}, 인물 영상클립 연결 {sum(p['n_clips'] for p in people.values())}")


if __name__ == "__main__":
    main()
