PY := backend/.venv/bin

.PHONY: install dev-api dev-web test lint format build image verify parking-data

install:
	cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
	cd frontend && npm ci

dev-api:
	cd backend && DJANGO_DEBUG=1 .venv/bin/python manage.py runserver

dev-web:
	cd frontend && npm run dev

test:
	cd backend && .venv/bin/pytest -q
	cd frontend && npm test

lint:
	cd backend && .venv/bin/ruff check . && .venv/bin/ruff format --check .
	cd frontend && npm run lint

format:
	cd backend && .venv/bin/ruff format . && .venv/bin/ruff check --fix .

build:
	cd frontend && npm run build

image:
	docker build -t headwind .

verify:
	python3 scripts/verify_plan.py --crosscheck

parking-data:
	backend/.venv/bin/python scripts/build_parking_data.py $(if $(STATES),--states $(STATES))
