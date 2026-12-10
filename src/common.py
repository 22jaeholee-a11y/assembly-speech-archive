"""공통 유틸: 인증키 로딩, 열린국회정보 Open API 호출."""
import json
import os
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"
REF = DATA / "ref"  # 참조 데이터(의원 명단 등). 작아서 저장소에 커밋한다.
API_BASE = "https://open.assembly.go.kr/portal/openapi/"
UA = {"User-Agent": "Mozilla/5.0 (assembly-archive prototype)"}


def load_key() -> str:
    key = os.environ.get("ASSEMBLY_API_KEY")
    env = ROOT / ".env"
    if not key and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.startswith("ASSEMBLY_API_KEY="):
                key = line.split("=", 1)[1].strip()
    if not key or "여기에" in key:
        raise SystemExit("ASSEMBLY_API_KEY 가 설정되지 않았습니다 (.env 또는 환경변수).")
    return key


def http_get(url: str, retries: int = 3, timeout: int = 40) -> bytes:
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            return urllib.request.urlopen(req, timeout=timeout).read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"요청 실패: {url.split('KEY=')[0]}… ({last})")


def api(service: str, **params) -> list[dict]:
    """한 서비스의 모든 페이지를 가져와 row 목록으로 반환. 데이터 없으면 []."""
    key = load_key()
    rows: list[dict] = []
    page, size = 1, 100
    while True:
        q = urllib.parse.urlencode(
            dict(KEY=key, Type="json", pIndex=page, pSize=size, **params)
        )
        data = json.loads(http_get(f"{API_BASE}{service}?{q}").decode("utf-8"))
        if service not in data:  # 오류/데이터 없음 (INFO-200 등)
            code = data.get("RESULT", {}).get("CODE", "")
            if code in ("INFO-200",):
                return rows
            raise RuntimeError(f"{service}: {data.get('RESULT')}")
        blocks = data[service]
        total = blocks[0]["head"][0]["list_total_count"]
        rows += blocks[1].get("row", []) if len(blocks) > 1 else []
        if page * size >= total:
            return rows
        page += 1
        time.sleep(0.3)
