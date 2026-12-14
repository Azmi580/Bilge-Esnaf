# esnaf-asistani geliştirme komutları
PROFILE ?= cpu
COMPOSE := docker compose -f deploy/docker-compose.yml --env-file .env

.PHONY: setup up up-gpu down logs migrate seed chat chat-local test test-unit test-integration eval lint fmt

setup:            ## Python ortamı (uv) + .env
	uv sync --extra dev
	@test -f .env || cp .env.example .env

up:               ## CPU demosu: postgres + api + worker (FakeLLM)
	$(COMPOSE) --profile cpu up -d --build

up-gpu:           ## GPU: + vLLM (Bilge-9B-base + LoRA)
	$(COMPOSE) --profile gpu up -d --build

down:
	$(COMPOSE) --profile cpu --profile gpu down

logs:
	$(COMPOSE) --profile $(PROFILE) logs -f --tail=100

migrate:          ## Alembic göçleri (sahip rolüyle, konteyner içinde)
	$(COMPOSE) --profile $(PROFILE) run --rm api esnaf migrate

seed:             ## Demo berber: Usta Berber Moda
	$(COMPOSE) --profile $(PROFILE) run --rm api esnaf seed

chat:             ## Terminalden demo sohbet (sahte WhatsApp webhook'larıyla)
	$(COMPOSE) --profile $(PROFILE) run --rm api esnaf chat

chat-local:       ## Docker'sız: bellek içi depo + FakeLLM
	uv run esnaf chat --memory

test:
	uv run pytest

test-unit:
	uv run pytest tests/unit

test-integration: ## Postgres gerektirir (ESNAF_TEST_DATABASE_URL ya da yerel Postgres 16)
	uv run pytest tests/integration

eval:             ## Model değerlendirmesi (evals/)
	uv run python -m evals.run_eval

lint:
	uv run ruff check .
	uv run mypy

fmt:
	uv run ruff check --fix .
