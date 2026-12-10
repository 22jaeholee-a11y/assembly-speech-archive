# 국회 발언 아카이브 (프로토타입)

국회 회의록을 발언 단위로 검색하고 회의 영상으로 이동하는 정적 사이트. LLM 사용 없음.

## 로컬 실행
```
pip install -r requirements.txt
# .env 에 ASSEMBLY_API_KEY=... (open.assembly.go.kr 에서 무료 발급)
python src/fetch.py --month 2026-11 --month 2026-12   # 수집 → data/db/YYYY-MM.db (이미 저장된 회의록은 건너뜀)
python src/build.py                                # dist/ 생성
npx pagefind --site dist                           # 검색 인덱스
python -m http.server -d dist 8000
```

## 배포 (Vercel) + 데이터 자동 갱신 (GitHub Actions)
**Vercel** (사이트 빌드·배포)
- Preset `Other`, Output Directory `dist`
- Build Command: `python src/build.py && npx --yes pagefind --site dist`
- 환경 변수: `SITE_URL` = 배포 주소(끝 `/` 없이). `BASE_URL`은 비워 둠.

**GitHub Actions** (`.github/workflows/update-data.yml`)
1. 저장소 Settings → Secrets and variables → Actions → `ASSEMBLY_API_KEY` 등록
2. 매일 05:00 KST에 수집 → `data/db` 커밋·푸시 → Vercel이 푸시를 감지해 자동 재배포
3. 수동 실행: Actions 탭 → daily-data-update → Run workflow (months 입력 가능)

## 데이터 저장
- 파싱 결과(회의·안건·발언·영상 클립)를 월별 SQLite 파일 `data/db/YYYY-MM.db` 에 누적. 저장소에 커밋됨(압축 시 월 약 13MB).
- 원본 HTML은 저장하지 않음(`--keep-raw` 로 data/raw 에 임시 보관 가능, git 제외).
- 같은 내용이면 파일을 다시 쓰지 않아 과거 월 파일은 커밋에 변화가 없음.

## 데이터 흐름
- 회의 목록: `ncwgseseafwbuheph`(위원회), `nzbyfwhwaoanttzje`(본회의) — 월 단위 조회
- 발언 영상 클립: `SPEAKLISTALL` (발언자·재생시간·영상 링크)
- 발언 본문: 회의록 뷰어 HTML (record.assembly.go.kr) 파싱 — `src/parse.py`
