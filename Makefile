.PHONY: help install test lint verify run docker-up docker-down kustomize

PYTHON ?= python3

help:
	@echo "install     pip install -e .[dev]"
	@echo "test        pytest"
	@echo "lint        ruff check src tests"
	@echo "verify      Tang-compatible gate (lint + test)"
	@echo "run         uvicorn slashbay.app:app --reload --port 8080"
	@echo "docker-up   docker compose up --build"
	@echo "docker-down docker compose down"
	@echo "kustomize   render deploy/overlays/prd-apps"

install:
	$(PYTHON) -m pip install -e ".[dev]"

test:
	$(PYTHON) -m pytest -q

lint:
	$(PYTHON) -m ruff check src tests

verify: lint test ## Tang verify gate for Slashbay itself

run:
	$(PYTHON) -m uvicorn slashbay.app:app --reload --host 127.0.0.1 --port 8080

docker-up:
	docker compose up --build

docker-down:
	docker compose down

kustomize:
	kubectl kustomize deploy/overlays/prd-apps
