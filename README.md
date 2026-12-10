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

## 자동 배포 (GitHub Pages)
1. 저장소 Settings → Secrets → `ASSEMBLY_API_KEY` 등록
2. Settings → Pages → Source: GitHub Actions
3. `.github/workflows/deploy.yml` 이 매일 05:00 KST에 수집→DB 커밋→빌드→배포. 실패하면 GitHub가 메일로 알림.

## 데이터 저장
- 파싱 결과(회의·안건·발언·영상 클립)를 월별 SQLite 파일 `data/db/YYYY-MM.db` 에 누적. 저장소에 커밋됨(압축 시 월 약 13MB).
- 원본 HTML은 저장하지 않음(`--keep-raw` 로 data/raw 에 임시 보관 가능, git 제외).
- 같은 내용이면 파일을 다시 쓰지 않아 과거 월 파일은 커밋에 변화가 없음.

## 데이터 흐름
- 회의 목록: `ncwgseseafwbuheph`(위원회), `nzbyfwhwaoanttzje`(본회의) — 월 단위 조회
- 발언 영상 클립: `SPEAKLISTALL` (발언자·재생시간·영상 링크)
- 발언 본문: 회의록 뷰어 HTML (record.assembly.go.kr) 파싱 — `src/parse.py`
