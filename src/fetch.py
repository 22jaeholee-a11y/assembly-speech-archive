"""수집: 회의 목록(API) + 회의록 뷰어 HTML(파싱 후 DB 저장) + 발언 영상 클립(API).

사용: python src/fetch.py --month 2026-11 [--month 2026-10] [--limit 20]
파싱 결과는 data/db/YYYY-MM.db (SQLite)에 누적 저장. 이미 저장된 회의록은 다시 받지 않는다.
"""
import argparse
import calendar
import datetime as dt
import re
import time
from collections import OrderedDict

import json

from common import RAW, REF, api, http_get
from db import Store
from parse import parse_agenda, parse_minutes

VIEWER = "https://record.assembly.go.kr/assembly/viewer/minutes/xml.do?id={id}&type=view"
SERVICES = {"committee": "ncwgseseafwbuheph", "plenary": "nzbyfwhwaoanttzje"}
TITLE_RE = re.compile(r"제(\d+)회 제(\d+)차")


def collect_meetings(months: list[str]) -> list[dict]:
    meetings: "OrderedDict[int, dict]" = OrderedDict()
    for month in months:
        for kind, svc in SERVICES.items():
            for r in api(svc, DAE_NUM=22, CONF_DATE=month):
                m = meetings.setdefault(
                    r["CONFER_NUM"],
                    {
                        "id": r["CONFER_NUM"],
                        "conf_id": r.get("CONF_ID"),
                        "title": r["TITLE"],
                        "kind": r.get("CLASS_NAME") or kind,
                        "committee": r.get("COMM_NAME") or r.get("CLASS_NAME") or "",
                        "date": r["CONF_DATE"],
                        "vod_url": r.get("VOD_LINK_URL"),
                        "pdf_url": r.get("PDF_LINK_URL"),
                        "agenda": [],
                    },
                )
                if r.get("SUB_NAME") and r["SUB_NAME"] not in m["agenda"]:
                    m["agenda"].append(r["SUB_NAME"])
                mt = TITLE_RE.search(r["TITLE"])
                if mt:
                    m["session"], m["round"] = mt.group(1), mt.group(2)
    return sorted(meetings.values(), key=lambda x: (x["date"], x["id"]), reverse=True)


def month_days(month: str) -> list[str]:
    """'2026-12' → 해당 월의 날짜 목록(오늘까지)."""
    y, m = map(int, month.split("-"))
    last = calendar.monthrange(y, m)[1]
    today = dt.date.today()
    return [
        d.isoformat()
        for d in (dt.date(y, m, n) for n in range(1, last + 1))
        if d <= today
    ]


def collect_vod(months: list[str]) -> list[dict]:
    """영상회의록 목록(회의록이 아직 공개되지 않은 최신 회의 포함). 이 API는 날짜별 조회만 가능."""
    out = []
    for month in months:
        for d in month_days(month):
            for r in api("WEBCASTVCONF", ERACO="제22대", CONF_DT=d):
                out.append(
                    {
                        "date": r["CONF_DT"],
                        "time": (r.get("CONF_PTM") or "").strip(),
                        "name": r["CONF_NM"],
                        "url": r["LINK_URL"],
                    }
                )
            time.sleep(0.2)
    return out


def collect_clips(dates: list[str]) -> list[dict]:
    clips = []
    for d in sorted(set(dates)):
        for r in api("SPEAKLISTALL", CT1=22, TAKING_DATE=d):
            clips.append(
                {
                    "date": r["TAKING_DATE"],
                    "session": str(int(r["CT2"])),
                    "round": str(int(r["CT3"])),
                    "title": r["TITLE"],
                    "persons": " ".join(r["ESSENTIAL_PERSON"].split()),
                    "duration": r["REC_TIME"],
                    "url": r["LINK_URL"],
                }
            )
        time.sleep(0.3)
    return clips


def sync_roster() -> None:
    """의원 명단(한글·한자 이름, 지역구)을 data/ref/members.json 에 저장 → 회의록의 한자 표기를 한글로 바꾸는 데 사용."""
    cur = api("nwvrqwxyaytdsfvhu")  # 현직 국회의원 인적사항
    allm = api("ALLNAMEMBER")  # 역대 국회의원(중도 퇴직자 포함)
    data = {
        "current": [{"hg": r["HG_NM"], "hj": r.get("HJ_NM") or "", "area": r.get("ORIG_NM") or ""} for r in cur],
        "all": [
            {"hg": r["NAAS_NM"], "hj": r.get("NAAS_CH_NM") or ""}
            for r in allm
            if "제22대" in (r.get("GTELT_ERACO") or "") and r.get("NAAS_CH_NM")
        ],
    }
    REF.mkdir(parents=True, exist_ok=True)
    path = REF / "members.json"
    text = json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True)
    if not path.exists() or path.read_text(encoding="utf-8") != text:  # 같으면 쓰지 않음
        path.write_text(text, encoding="utf-8")
    print(f"의원 명단 {len(data['current'])}명(현직) / 제22대 역대 {len(data['all'])}명")


def sync_minutes(meetings: list[dict], store: Store, keep_raw: bool = False) -> None:
    """회의록을 파싱해 DB에 저장. 이미 파싱된 회의는 메타데이터만 갱신(재다운로드 없음)."""
    RAW.mkdir(parents=True, exist_ok=True)
    new = 0
    for i, m in enumerate(meetings, 1):
        if store.has_parsed(m["id"], m["date"]):
            store.save_meeting(m)
            continue
        path = RAW / f"{m['id']}.html"
        if path.exists():  # 이전 버전에서 받아둔 원본이 있으면 재사용
            html = path.read_text(encoding="utf-8")
        else:
            print(f"[{i}/{len(meetings)}] 회의록 다운로드 {m['title']}", flush=True)
            try:
                html = http_get(VIEWER.format(id=m["id"])).decode("utf-8")
            except RuntimeError as e:
                print("  실패(다음 실행에서 재시도):", e)
                continue
            time.sleep(1.0)  # 서버 부담 최소화
            if keep_raw:
                path.write_text(html, encoding="utf-8")
        store.save_meeting(m, items=parse_agenda(html), speeches=parse_minutes(html))
        new += 1
    print(f"새로 저장한 회의록 {new}건")


HEADER_RE = re.compile(r"제22대국회\s*제(\d+)회\s*\([^)]*\)\s*제(\d+)차\s*(.+?)\s*\((\d{4})\.(\d{2})\.(\d{2})\.\)")
PROBE_BACK = 260   # 가장 큰 회의 ID에서 이만큼 뒤까지의 빈 번호를 점검
PROBE_AHEAD = 40   # 가장 큰 회의 ID 이후로 이만큼 앞까지 점검


def _compact(t: str) -> str:
    return re.sub(r"[\s()]", "", t)


def discover_missing(store: Store, vod: list[dict], known_kinds: dict[str, str] | None = None, months: list[str] | None = None, lo_id: int = 0) -> None:
    """열린국회정보 API 목록에 빠졌지만 회의록 뷰어에는 공개된 22대 회의를 찾아 저장한다.

    회의 ID(뷰어 id)는 연속 번호라, DB에 없는 번호를 뷰어에서 직접 조회한다.
    - 22대가 아니거나 형식이 다른 번호는 data/ref/probe_skip.json 에 기록해 다시 조회하지 않는다.
    - 아직 발언이 없는(미공개) 번호는 기록하지 않고 다음 실행에서 다시 확인한다.
    """
    skip_path = REF / "probe_skip.json"
    skip = set(json.loads(skip_path.read_text(encoding="utf-8"))) if skip_path.exists() else set()
    known = store.known_ids()
    if not known:
        return
    hi = max(known)
    cands = [i for i in range(max(hi - PROBE_BACK, lo_id), hi + PROBE_AHEAD + 1) if i not in known and i not in skip]
    print(f"뷰어 직접 확인 대상 {len(cands)}건(API 목록에 없는 회의 ID)", flush=True)
    found, new_skip = 0, set()
    for i in cands:
        try:
            html = http_get(VIEWER.format(id=i)).decode("utf-8")
        except RuntimeError:
            time.sleep(1.0)
            continue
        time.sleep(1.0)
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
        x = HEADER_RE.search(text)
        if not x:
            if len(html) > 5000:   # 본문은 있으나 22대 회의 형식이 아님 → 다시 조회하지 않음
                new_skip.add(i)
            continue
        sess, rnd, name, y, mo, d = x.groups()
        speeches = parse_minutes(html)
        if not speeches:
            continue  # 아직 회의록 본문이 없음 → 다음에 재확인
        base_name = "국회본회의" if name == "본회의" else re.sub(r"\s+", " ", re.sub(r"\((.+?)\)", r" \1", name)).strip()
        date = f"{y}-{mo}-{d}"
        if months and date[:7] not in months:
            continue  # 요청한 달 밖의 회의는 저장하지 않음(월 DB가 일부만 채워지는 것 방지)
        items = parse_agenda(html)
        committee = base_name
        kind = "국회본회의" if base_name == "국회본회의" else (known_kinds or {}).get(base_name.split(" ")[0], "상임위원회")
        key = _compact(name)
        vurl = next((v["url"] for v in vod if v["date"] == date and f"제{int(rnd)}차" in v["name"]
                     and _compact(v["name"]).endswith(key)), None)
        m = {
            "id": i, "conf_id": None, "kind": kind, "committee": committee, "date": date,
            "session": sess, "round": str(int(rnd)),
            "title": f"제22대 제{sess}회 제{int(rnd)}차 {base_name} ({y}년 {mo}월 {d}일)",
            "vod_url": vurl, "pdf_url": f"https://record.assembly.go.kr/assembly/viewer/minutes/download/pdf.do?id={i}",
            "agenda": [it["label"] for it in items][:50],
        }
        print(f"  발견 {i}: {m['title']} (발언 {len(speeches)}건)", flush=True)
        store.save_meeting(m, items=items, speeches=speeches)
        found += 1
    if new_skip:
        skip_path.write_text(json.dumps(sorted(skip | new_skip)), encoding="utf-8")
    print(f"API 목록에 없던 회의록 {found}건 추가")


def reparse_all(store: Store, months: list[str], keep_raw: bool = False) -> None:
    """DB에 저장된 모든 회의를 다시 파싱해 저장(파서 형식이 바뀐 뒤 한 번 실행). 로컬 원본 캐시가 있으면 재사용."""
    from db import DBDIR, _connect
    n = 0
    for mo in months:
        path = DBDIR / f"{mo}.db"
        if not path.exists():
            continue
        con = _connect(path)
        rows = con.execute("SELECT * FROM meetings WHERE parsed=1 ORDER BY date, id").fetchall()
        con.close()
        for r in rows:
            m = dict(r)
            m["agenda"] = json.loads(m["agenda"] or "[]")
            raw = RAW / f"{m['id']}.html"
            if raw.exists():
                html = raw.read_text(encoding="utf-8")
            else:
                print(f"다운로드 {m['id']} {m['title']}", flush=True)
                html = http_get(VIEWER.format(id=m["id"])).decode("utf-8")
                time.sleep(1.0)
                if keep_raw:
                    RAW.mkdir(parents=True, exist_ok=True)
                    raw.write_text(html, encoding="utf-8")
            store.save_meeting(m, items=parse_agenda(html), speeches=parse_minutes(html))
            n += 1
    print(f"재파싱 {n}건")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--month", action="append", required=True, help="예: 2026-11")
    ap.add_argument("--limit", type=int, default=0, help="최신 회의 N개만(프로토타입용)")
    ap.add_argument("--reparse", action="store_true", help="저장된 회의록을 모두 다시 파싱(파서 형식 변경 시)")
    ap.add_argument("--keep-raw", action="store_true", help="원본 HTML도 data/raw 에 보관(디버깅용)")
    a = ap.parse_args()

    if a.reparse:
        st = Store()
        reparse_all(st, a.month, a.keep_raw)
        st.close()
        return
    meetings = collect_meetings(a.month)
    if a.limit:
        meetings = meetings[: a.limit]
    print(f"회의 {len(meetings)}건")
    sync_roster()
    store = Store()
    sync_minutes(meetings, store, a.keep_raw)
    vod = collect_vod(a.month)
    print(f"영상회의록 목록 {len(vod)}건")
    store.save_vod(vod)
    discover_missing(store, vod, {m.get("committee", "").split(" ")[0]: m.get("kind") for m in meetings if m.get("kind")},
                     months=a.month, lo_id=min((m["id"] for m in meetings), default=0) - 5)
    clips = collect_clips([m["date"] for m in meetings] + [v["date"] for v in vod])
    print(f"발언 영상 클립 {len(clips)}건")
    store.save_clips(clips)
    store.close()


if __name__ == "__main__":
    main()
