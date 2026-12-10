"""SQLite 저장소 (월별 파일): data/db/YYYY-MM.db

월별로 나누는 이유: 매일 바뀌는 최근 월 파일만 git 커밋에 새로 쌓이고, 과거 월은 그대로 유지된다.
저장 대상은 '파싱된 결과'(회의, 안건, 발언, 영상 클립, 영상 목록). 원본 HTML은 저장하지 않는다.
"""
import json
import sqlite3
from pathlib import Path

from common import DATA

DBDIR = DATA / "db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
  id INTEGER PRIMARY KEY,
  conf_id TEXT, title TEXT NOT NULL, kind TEXT, committee TEXT,
  date TEXT NOT NULL, session TEXT, round TEXT,
  vod_url TEXT, pdf_url TEXT,
  agenda TEXT,            -- JSON: API가 준 안건명 목록
  items TEXT,             -- JSON: 회의록 뷰어에서 파싱한 안건(법안ID 포함)
  parsed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS speeches (
  meeting_id INTEGER NOT NULL, idx INTEGER NOT NULL,
  item INTEGER, name TEXT, position TEXT, area TEXT, is_member INTEGER, text TEXT,
  PRIMARY KEY (meeting_id, idx)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS clips (
  url TEXT PRIMARY KEY, date TEXT, session TEXT, round TEXT,
  title TEXT, persons TEXT, duration TEXT
);
CREATE TABLE IF NOT EXISTS vod (
  url TEXT PRIMARY KEY, date TEXT, time TEXT, name TEXT
);
CREATE INDEX IF NOT EXISTS ix_meetings_date ON meetings(date);
"""


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


class Store:
    """쓰기용: 날짜의 월(YYYY-MM)에 맞는 DB 파일을 필요할 때 연다."""

    def __init__(self) -> None:
        self._cons: dict[str, sqlite3.Connection] = {}

    def _con(self, date: str) -> sqlite3.Connection:
        month = date[:7]
        if month not in self._cons:
            self._cons[month] = _connect(DBDIR / f"{month}.db")
        return self._cons[month]

    def known_ids(self) -> set[int]:
        """DB(모든 월)에 이미 있는 회의 ID."""
        ids: set[int] = set()
        for path in sorted(DBDIR.glob("*.db")):
            con = _connect(path)
            ids |= {r[0] for r in con.execute("SELECT id FROM meetings")}
            con.close()
        return ids

    def has_parsed(self, meeting_id: int, date: str) -> bool:
        row = self._con(date).execute("SELECT parsed FROM meetings WHERE id=?", (meeting_id,)).fetchone()
        return bool(row and row["parsed"])

    def save_meeting(self, m: dict, items: list[dict] | None = None, speeches: list[dict] | None = None) -> None:
        """회의 메타데이터는 항상 갱신. items/speeches를 주면(파싱 성공) 함께 교체 저장한다."""
        con = self._con(m["date"])
        meta = (m.get("conf_id"), m["title"], m.get("kind"), m.get("committee"), m.get("session"), m.get("round"),
                m.get("vod_url"), m.get("pdf_url"), json.dumps(m.get("agenda", []), ensure_ascii=False))
        if items is None:  # 메타데이터만 갱신하는 경우: 값이 같으면 파일을 건드리지 않는다(불필요한 git 변경 방지)
            cur = con.execute(
                "SELECT conf_id,title,kind,committee,session,round,vod_url,pdf_url,agenda FROM meetings WHERE id=?",
                (m["id"],),
            ).fetchone()
            if cur is not None and tuple(cur) == meta:
                return
        with con:
            con.execute(
                """INSERT INTO meetings (id, conf_id, title, kind, committee, date, session, round, vod_url, pdf_url, agenda)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET conf_id=excluded.conf_id, title=excluded.title, kind=excluded.kind,
                     committee=excluded.committee, date=excluded.date, session=excluded.session, round=excluded.round,
                     vod_url=excluded.vod_url, pdf_url=excluded.pdf_url, agenda=excluded.agenda""",
                (m["id"], m.get("conf_id"), m["title"], m.get("kind"), m.get("committee"), m["date"],
                 m.get("session"), m.get("round"), m.get("vod_url"), m.get("pdf_url"),
                 json.dumps(m.get("agenda", []), ensure_ascii=False)),
            )
            if items is not None:  # 파싱을 수행함(발언이 0건이어도 재다운로드하지 않도록 parsed=1)
                con.execute("DELETE FROM speeches WHERE meeting_id=?", (m["id"],))
                con.executemany(
                    "INSERT INTO speeches VALUES (?,?,?,?,?,?,?,?)",
                    [(m["id"], i, s["item"], s["name"], s["position"], s["area"], int(s["is_member"]), s["text"])
                     for i, s in enumerate(speeches or [], 1)],
                )
                con.execute("UPDATE meetings SET items=?, parsed=1 WHERE id=?",
                            (json.dumps(items, ensure_ascii=False), m["id"]))

    def save_clips(self, clips: list[dict]) -> None:
        for c in clips:
            con = self._con(c["date"])
            row = (c["url"], c["date"], c["session"], c["round"], c["title"], c["persons"], c["duration"])
            if tuple(con.execute("SELECT * FROM clips WHERE url=?", (c["url"],)).fetchone() or ()) == row:
                continue
            with con:
                con.execute("INSERT OR REPLACE INTO clips VALUES (?,?,?,?,?,?,?)", row)

    def save_vod(self, vod: list[dict]) -> None:
        for v in vod:
            con = self._con(v["date"])
            row = (v["url"], v["date"], v["time"], v["name"])
            if tuple(con.execute("SELECT * FROM vod WHERE url=?", (v["url"],)).fetchone() or ()) == row:
                continue
            with con:
                con.execute("INSERT OR REPLACE INTO vod VALUES (?,?,?,?)", row)

    def close(self) -> None:
        for con in self._cons.values():
            con.close()
        self._cons.clear()


def load_all() -> tuple[list[dict], list[dict], list[dict]]:
    """읽기용: 모든 월 DB를 합쳐 (meetings[발언·안건 포함], clips, vod) 반환. 파싱 완료된 회의만."""
    meetings, clips, vod = [], [], []
    for path in sorted(DBDIR.glob("*.db")):
        con = _connect(path)
        by_id: dict[int, list[dict]] = {}
        for r in con.execute("SELECT * FROM speeches ORDER BY meeting_id, idx"):
            by_id.setdefault(r["meeting_id"], []).append(
                {"idx": r["idx"], "item": r["item"] or 0, "name": r["name"], "position": r["position"],
                 "area": r["area"], "is_member": bool(r["is_member"]), "text": r["text"]}
            )
        for r in con.execute("SELECT * FROM meetings WHERE parsed=1"):
            meetings.append(
                {"id": r["id"], "conf_id": r["conf_id"], "title": r["title"], "kind": r["kind"],
                 "committee": r["committee"], "date": r["date"], "session": r["session"], "round": r["round"],
                 "vod_url": r["vod_url"], "pdf_url": r["pdf_url"], "agenda": json.loads(r["agenda"] or "[]"),
                 "items": json.loads(r["items"] or "[]"), "speeches": by_id.get(r["id"], [])}
            )
        clips += [dict(r) for r in con.execute("SELECT * FROM clips")]
        vod += [dict(r) for r in con.execute("SELECT * FROM vod")]
        con.close()
    meetings.sort(key=lambda m: (m["date"], m["id"]), reverse=True)
    return meetings, clips, vod
