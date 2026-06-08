# 꽃을담다 파트너스 — 광고 라이브러리 모니터 (Apify 버전)

기존 카페 대상 차메뉴 납품 경쟁사(커피창고, 우즈커피/타바론, 스윗딜라이트)의
페이스북 광고를 매일 자동으로 훑어, 우리에게 어떤 소재가 필요한지 시그널을 준다.

## 왜 Apify인가
공식 메타 광고 라이브러리 API는 한국 상업 광고를 반환하지 않는다(EU/정치 광고만).
Apify 액터는 공개 라이브러리에서 한국 상업 광고를 정상적으로 가져온다. 검증 완료.
단, 상업 광고라 성과 수치(스펜드/노출)는 없다. 소재 수명과 변형 수를 프록시로 쓴다.

## 준비
1. Apify 계정(Free, 카드 불필요). 콘솔 Settings > API에서 Personal API token 복사.
2. 파이썬 + requests (이미 설치됨).

## 매일 실행 (PowerShell)
```
$env:APIFY_TOKEN="너의_apify_토큰"
python monitor.py
```
- 경쟁사/우리 광고를 긁어 data/raw_날짜.json 저장
- 수명·변형·신규/중단을 계산해 data/diff_날짜.json 생성
- 그다음 클로드 코드가 CLAUDE.md 지시대로 diff를 읽고 다이제스트 작성

## 무인 자동화
n8n 스케줄 트리거에서 매일 이 스크립트를 실행하거나, Apify 호출 자체를 n8n HTTP
노드로 옮겨도 된다. 토큰은 코드가 아니라 환경변수/시크릿에 둔다.
Windows 단독이면 작업 스케줄러로 매일 아침 monitor.py 실행.

## config.json
- competitors / self: 각 항목은 page_id(정확) 또는 keyword(임시) 중 하나.
  커피창고 page_id(763798203762114)는 확인됨. 나머지도 한 번씩 돌려 page_id를
  확보해 keyword를 page_id로 바꾸면 노이즈가 사라진다.
- winner_days: 이 일수 이상 살아남은 소재를 winner로 본다(기본 14).
- max_ads_per_query: 한 번에 가져올 최대 광고 수.
- apify_actor: curious_coder~facebook-ads-library-scraper (API용 ~ 표기).

## 비용
1,000개당 약 0.75달러. 경쟁사 3~5곳 매일이면 월 몇 달러 수준. Free 크레딧으로 시작.

## 입력 키 주의
fetch_apify는 액터 입력을 {urls, count}로 보낸다. 혹시 액터가 다른 키를 쓰면
Apify가 에러 본문을 그대로 출력하니 거기 맞춰 한 줄만 고치면 된다.

## 파일
- config.json — 경쟁사/우리 타깃, 국가, 액터, 임계치
- src/monitor.py — Apify 수집 + 수명 + diff
- angle_taxonomy.md — 납품 광고 앵글 체계
- CLAUDE.md — 매일 아침 클로드 코드 작업 지시
- data/ — 스냅샷, 상태, diff (자동 생성)

## 다음(v2)
우리 B2B 캠페인 실제 성과(Meta Marketing API)를 붙여서 경쟁 소재 앵글 ↔ 우리
리드 단가·상담 전환 비교까지. 처음 만든 마케팅 API 앱이 그 용도로 쓰인다.

## 클라우드 무인 자동 (Claude Code Routines)
기기 꺼져 있어도 앤트로픽 클라우드에서 매일 자동 실행된다. 매 실행은 저장소를
새로 클론하므로 실행 사이 로컬 파일이 안 남는다. 그래서 v1은 무상태로 설계됐고,
경쟁 신호는 recently_launched(최근 N일 내 시작)와 long_running(장수)로 잡는다.
둘 다 메타가 주는 실제 시작일 기반이라 상태 누적이 필요 없다.

세팅 순서:
1. 이 프로젝트를 GitHub 저장소에 올린다(루틴이 매 실행 클론함).
2. claude.ai/code/routines → New Routine.
3. 저장소 선택. 환경변수에 APIFY_TOKEN 추가. 네트워크 접근은 api.apify.com 허용.
4. 커넥터에서 Slack을 남긴다(다이제스트 발행용). 나머지는 빼도 됨.
5. 프롬프트 칸에 routine-prompt.md 내용을 붙여넣는다.
6. 스케줄: 매일, 시간은 로컬 기준. 지터를 피하려고 정각/30분 말고 :03 같은 분을
   고른다(예: 매일 09:03). 최소 간격은 1시간.
7. Run now로 한 번 테스트하고 Slack에 다이제스트가 오는지 확인.

진짜 신규/중단 일대일 추적까지 원하면, 매 실행 스냅샷을 Notion이나 Drive 커넥터에
저장해 다음 실행에서 비교하게 확장하면 된다(v2).
