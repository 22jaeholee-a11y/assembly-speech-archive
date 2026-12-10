"""회의록 뷰어 HTML → 발언 목록."""
import re
from bs4 import BeautifulSoup


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\xa0", " ")).strip()


def parse_minutes(html: str) -> list[dict]:
    """반환: [{name, position, area, is_member, text}] (회의 진행 순서)."""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for sp in soup.select("div.speaker"):
        talk = sp.select_one("div.talk")
        if not talk:
            continue
        man = sp.select_one("div.man")
        name = pos = area = ""
        if man:
            n = man.select_one(".name")
            name = _clean(n.get_text()) if n else ""
            p = man.select_one(".position")
            pos = _clean(p.get_text()) if p else ""
            a = man.select_one(".area")
            area = _clean(a.get_text()).strip("()") if a else ""
            if not name:  # 이름 요소가 없는 발언자(정부 측 등): 텍스트 전체
                name = _clean(man.get_text())
        lines = [_clean(s.get_text()) for s in talk.select("span.spk_sub")]
        lines = [l for l in lines if l]
        if not lines:
            text = _clean(talk.get_text(" "))
            lines = [text] if text else []
        if not lines:
            continue
        item = next((int(c[4:]) for c in (sp.get("class") or []) if re.fullmatch(r"item\d+", c)), 0)
        out.append(
            {
                "item": item,
                "name": name or "(발언자 미상)",
                "position": pos,
                "area": area,
                "is_member": bool(area),  # 지역구/비례 표기가 있으면 국회의원
                "text": "\n".join(lines),  # 원본의 줄(문단) 구분을 유지
            }
        )
    return out


BILL_RE = re.compile(r"billId=([^&\"'#\s]+)")


def parse_agenda(html: str) -> list[dict]:
    """안건 목록: [{n, label, bill_id|None, url|None}] (n = 뷰어의 itemN 번호)."""
    soup = BeautifulSoup(html, "html.parser")
    items = []
    for p in soup.select("p.angun"):
        a = p.select_one("a.tit")
        if not a or not re.fullmatch(r"item\d+", a.get("id") or ""):
            continue
        href = a.get("href") or ""
        m = BILL_RE.search(href)
        lv = next((int(c[2:]) for c in (p.get("class") or []) if re.fullmatch(r"pl\d+", c)), 10)
        items.append(
            {
                "level": lv,
                "n": int(a["id"][4:]),
                "label": _clean(a.get_text()),
                "bill_id": m.group(1) if m else None,
                "url": href if m else None,
            }
        )
    return items
