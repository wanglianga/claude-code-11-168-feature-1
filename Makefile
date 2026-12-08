.PHONY: backend frontend build test e2e compose-up

backend:
	cd backend && .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

frontend:
	cd frontend && npm run dev

build:
	cd frontend && npm run build

test:
	cd backend && .venv/bin/python -m pytest tests -q

e2e:
	cd backend && .venv/bin/python ../e2e/run_e2e.py && .venv/bin/python ../e2e/run_pause.py

e2e-breakout:
	cd backend && .venv/bin/python ../e2e/run_breakout.py

compose-up:
	docker compose up --build
