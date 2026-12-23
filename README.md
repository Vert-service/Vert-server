# Vert-server

Django + DRF 서버. 몬테카를로 시즌 시뮬레이션 API.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env          # DB 기본값은 MySQL (테스트용으로만 DB_ENGINE=sqlite)
.venv/bin/python manage.py migrate
.venv/bin/python manage.py seed_demo
.venv/bin/python manage.py runserver 0.0.0.0:8000
```

주요 API: `/api/leagues/`, `/api/leagues/<id>/{standings,fixtures,probabilities,simulate,scenarios,key-matches,rooting}/`

## 추가 기능
- 멀티 리그: `manage.py seed_leagues` (라리가/분데스리가/세리에A/K리그1)
- 라이브: `POST /api/live/<match_id>/events/` (X-Admin-Key, kind=kickoff|goal|red|injury|fulltime) → 확률 스냅샷·AI 브리핑(규칙 기반) 생성, `GET /api/leagues/<id>/live/`
- 예측/티어/하입: `X-Device-Id` 헤더 기반 익명 유저. 정산: `manage.py settle_season EPL ARS --top MCI,ARS`. 데모 유저: `seed_demo_community`
- 알림: 규칙(`/api/alerts/rules/`) + `/api/alerts/check/` (인앱 알림함, 기기 토큰은 `/api/devices/`에 저장만)
- Pro: `manage.py grant_pro <device_id>` 후 `X-Api-Key`로 `/api/pro/...`. 사이트에 붙이는 iframe 은 `/api/pro/embed/<league_id>/?key=<widget_key>` (`/api/membership/` 의 `widget_key`, API 키는 넣지 말 것)
- 크리에이터(애드온): `manage.py grant_creator <device_id> [--days N] [--revoke]` → 위젯 `/api/widget/<league_id>/?key=<widget_key>`, 채널명 `PATCH /api/creator/`
- 스토어 구독(RevenueCat): `.env` 에 `REVENUECAT_SECRET_KEY`, `REVENUECAT_WEBHOOK_AUTH`. 웹훅 주소는 `/api/webhooks/revenuecat/`, entitlement 이름은 `plus`·`pro`·`creator`. 구매 직후 앱은 `POST /api/membership/sync/` 를 호출
- 선호 선택용 카탈로그: `manage.py import_catalog` (Wikidata에서 축구·야구·농구·배구 리그와 구단), `GET /api/catalog/{sports,leagues}/`. 선수는 구단별 최초 조회 시 가져와 캐시
- 회원: `/api/auth/{email/request,email/verify,signup,login,logout,me}/`, 로그인 후 `Authorization: Token <token>`. 메일은 `.env`의 `EMAIL_*`, 비어 있으면 콘솔 출력
- 기본 알림: `/api/alerts/preferences/`(5% 단위, 기본 50%), 경기 예측 `/api/leagues/<id>/match-predictions/`. 경기 종료 시 예측·선호 구단 결과와 우승 확률 돌파 알림 생성

## 실제 순위·일정

1. https://www.football-data.org 에서 무료 키를 발급받아 `.env` 의 `FOOTBALL_DATA_API_KEY` 에 입력
2. `.venv/bin/python manage.py sync_football --loop 10` (EPL·라리가·분데스·세리에A, K리그는 데모 데이터)
3. 데모 경기 날짜가 지나면 `.venv/bin/python manage.py refresh_demo_dates`
4. 킥오프 전 브리핑(플러스·프로)은 경기 1시간 안쪽에 한 번 보냅니다. `manage.py send_briefings --loop 10` 으로 띄우거나 cron 에 10분 간격으로 등록
5. 랭킹은 낮 12시(KST) 기준. 정각에 만들려면 cron 에 등록 (경로는 설치 위치에 맞게)
   ```
   CRON_TZ=Asia/Seoul
   0 12 * * * cd /절대경로/Vert-server && /절대경로/Vert-server/.venv/bin/python manage.py refresh_ranking
   ```
   `CRON_TZ` 를 지원하지 않고 시간대가 UTC 인 스케줄러는 `0 3 * * *` 로 등록합니다.
   cron 보다 먼저 온 조회가 그날 스냅샷을 만들 수 있으며, 이후 `refresh_ranking` 은 그 스냅샷을 바꾸지 않습니다.
