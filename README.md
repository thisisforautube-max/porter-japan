# 👜 아마존 재팬 포터 PWA

아마존 재팬(`amazon.co.jp`)의 **요시다 포터(吉田カバン PORTER) 가방**을 매일 **13:00(한국시간)**에 자동으로 모아, 안드로이드 폰 홈 화면에 앱처럼 설치해 보는 웹앱(PWA)입니다.

- 맨 왼쪽 위 **`👜 아마존 재팬 포터` 제목을 누르면 필터·정렬이 초기화되고 맨 위로 부드럽게 스크롤**됩니다.
- 필터: **프라임 상태(전체 · 프라임 · 미확인)**, **쿠폰·세일만 보기 토글**, **키워드 검색**(TANKER, FLASH, SACOCHE 등)
- 정렬 토글: **가격 낮은순 ↕ → 가격 높은순 ↕ → 최신 변동순 ↕** (기본 가격 낮은순, `sessionStorage`에 저장)
- 상품 카드(사진·제목·카드 전체)를 누르면 바로 `https://www.amazon.co.jp/dp/{ASIN}` 새 탭으로 이동합니다. (별도 `보기` 버튼 없음)
- 표시 정보: 썸네일, 상품명, 엔화 `¥`, 원화 환산 `₩`(+ 헤더 환율 표기), 포인트 %, 쿠폰·세일 배지, 프라임 배지(프라임 / 프라임 미확인)
- 맨 위 **`*특이사항`**: 전일 최종 스냅샷(`prev_day_snapshot.json`) 대비 **신규 등록 / 가격 인하 / 가격 인상 / 쿠폰·세일 발생 / 목록 내려감**을 작은 썸네일(56px·48px)과 함께 표시
- 라이트/다크 모드 자동 대응, 오프라인에서도 마지막 데이터 표시(Service Worker `porter-pwa-v1`)
- 환율: `data.json`에 저장된 수집 시점 환율을 쓰고, 앱을 열면 **실시간 JPY→KRW 환율**(open.er-api.com)을 다시 조회해 원화 표시를 갱신합니다(3시간 캐시, 실패 시 저장값 유지).

## 파일 구성

| 파일 | 설명 |
|---|---|
| `index.html` | PWA 본체 (화면·필터·검색·정렬·렌더링) |
| `manifest.json` | 앱 이름/아이콘/standalone 설정 |
| `sw.js` | Service Worker (`CACHE_NAME = 'porter-pwa-v1'`, `data.json` 네트워크 우선, 정적 파일 캐시) |
| `icon-192.png` · `icon-512.png` | 앱 아이콘 (네이비 가방 실루엣 + PORTER) |
| `data.json` | 현재 목록(874개) + `*특이사항` + 환율 데이터 |
| `prev_day_snapshot.json` | 전일 최종 기준 스냅샷 (성공적으로 전체 수집한 실행에서만 갱신) |
| `thumbs/` | 상품 썸네일 (`{ASIN}.jpg`, 160px JPEG) |
| `scrape.py` · `requirements.txt` | 수집 스크립트와 의존성(`requests`, `lxml`, `Pillow`) |
| `.github/workflows/update.yml` | 매일 13:00 KST(`0 4 * * *`) 자동 수집 → 커밋 → GitHub Pages 배포 (`workflow_dispatch` 수동 실행 포함) |

## 초기 데이터

`data.json`·`prev_day_snapshot.json`·`thumbs/`는 2026-12-22 13:45 KST에 수집한 스냅샷(가방 874개)으로 시작합니다.
- 12-22 전체 정리본의 가방 868개 + 같은 검색 원본에서 매일 수집 규칙으로 추가 확인된 요시다 포터 가방 6개(라게지레벨·프로텍션 등)
- 프라임 174 · 프라임 아님 357 · 프라임 미확인 343 (상세 미확인)
- 쿠폰·세일 0 · 포인트 표시 808
- 가격대 ¥11,000 ~ ¥143,000 (중위 ¥41,800), 환율 1¥ = 8.2514원 기준
- 지갑·코인케이스·카드케이스·키케이스·포치·PC/가먼트 케이스 등 소품과 비(非)요시다 브랜드(Flowfold 등)는 제외
- 초기 `prev_day_snapshot.json`은 이 스냅샷과 같으므로, 첫 자동 갱신(13:00)부터 `*특이사항`이 채워집니다.

## GitHub Pages로 배포하기

1. 저장소 **Settings → Pages → Build and deployment → Source**를 **GitHub Actions**로 선택합니다.
2. 저장소의 **Actions** 탭 → `아마존 재팬 포터 자동 갱신` → **Run workflow**를 한 번 실행합니다. (2~8분)
   - 끝나면 `https://<GitHub아이디>.github.io/porter-japan/` 주소로 열립니다. (Pages 설정 화면에도 주소가 표시됩니다)
3. Actions 실행 중 `git push`가 권한 오류로 실패하면 **Settings → Actions → General → Workflow permissions**를 **Read and write permissions**로 바꿔 주세요.

이후에는 매일 **13:00 KST**에 자동으로 돌아갑니다. (GitHub Actions 스케줄은 몇 분 늦게 시작될 수 있습니다)

> GitHub App 연결에 `workflows` 권한이 없어 `.github/workflows/update.yml`은 저장소 웹에서 직접 추가해야 합니다. (Add file → Create new file → `.github/workflows/update.yml`)

## 안드로이드 '홈 화면에 추가' (3줄)

1. 크롬에서 배포 주소를 엽니다.
2. 오른쪽 위 **⋮ 메뉴 → 홈 화면에 추가**(또는 **앱 설치**) → **설치**를 누릅니다.
3. 홈 화면의 **아마존 포터** 아이콘을 눌러 앱처럼 엽니다.

## 수집 스크립트 (`scrape.py`) — 503 과다 요청 방어

- **검색 목록 페이지 위주로 가볍게 전체 수집**: 검색어 8개 × 최대 10페이지, 페이지 사이 1.5~3.0초 랜덤 간격.
- **상세 페이지는 확인이 필요한 상품만**: ① 쿠폰·세일 의심 ② 신규 ③ 가격 변동 ④ 포인트(%) 변동 ⑤ 프라임 미확인(하루 조금씩 해소) 순으로 최대 40개, 요청 사이 1.5~3.0초 랜덤 간격.
- **503 / 429 / 캡차 감지 시 즉시 중단**: 남은 요청을 멈추고, 이전 스냅샷과 합친 부분 결과로 `data.json`만 갱신합니다. `prev_day_snapshot.json`은 그대로 두어 다음 정상 실행에서 비교합니다. (`partial: true`, `warning` 기록 → 앱 상단에 안내 배너)
- 썸네일은 새 상품만 하루 최대 80개까지 내려받아 160px JPEG로 저장합니다.

### 수동 실행

```bash
pip install -r requirements.txt
python3 scrape.py                 # 전체 수집 (기본)
python3 scrape.py --max-details 0 # 상세 조회 없이 검색 목록만 (가장 가벼움)
python3 scrape.py --max-search-pages 1 --limit-queries 1 --max-details 2 --dry-run  # 가벼운 점검
```

### 로컬에서 화면 테스트하기

```bash
cd porter-pwa
python3 -m http.server 8000
# 브라우저에서 http://localhost:8000 열기
```

> `index.html`을 파일로 직접 열면(`file://`) 브라우저 보안 때문에 `data.json`을 못 읽습니다. 위처럼 간단한 정적 서버로 열어 주세요.

## GitHub 없이 쓰기

이 폴더를 그대로 정적 호스팅(또는 로컬 서버)에 올려도 앱은 똑같이 동작합니다. 다만 자동 갱신은 GitHub Actions가 하므로, GitHub에 올리지 않으면 데이터 갱신은 `python3 scrape.py`를 직접 실행해야 합니다.
