# Vert-server

Django + DRF 서버. 몬테카를로 시즌 시뮬레이션 API.

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env          # DB 기본값은 MySQL (테스트용으로만 DB_ENGINE=sqlite)
.venv/bin/python manage.py migrate
.venv/bin/python manage.py seed_demo
.venv/bin/python manage.py runserver 0.0.0.0:8000
```

주요 API: `/api/leagues/`, `/api/leagues/<id>/{standings,fixtures,probabilities,simulate,scenarios,key-matches}/`
