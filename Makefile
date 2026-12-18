CONFIG ?= baseline
CONCURRENCY ?= 4
export CONFIG
export HF_HOME := $(CURDIR)/.nimbusdesk/huggingface
PY := .venv/bin/python

.PHONY: init up down health seed test eval load clean llm

init:
	uv sync --locked --python 3.11
	$(PY) settings.py

up: init
	docker compose up -d --wait db
	$(PY) manage.py up

health:
	curl -fsS http://127.0.0.1:8082/health

seed: up

test: init
	$(PY) tools/validate_data.py
	$(PY) -m unittest discover -s tests -v

eval: init
	docker compose up -d --wait db
	$(PY) evaluate.py data/cases_eval.jsonl data/cases_extra.jsonl

load:
	$(PY) load.py $(CONFIG) $(CONCURRENCY)

down:
	$(PY) manage.py down
	docker compose down

clean: down
	docker compose down -v
	$(PY) -c "from pathlib import Path; import shutil; shutil.rmtree('.nimbusdesk/knowledge', ignore_errors=True); Path('.nimbusdesk/tickets.sqlite').unlink(missing_ok=True)"

llm:
	VLLM_NO_USAGE_STATS=1 $(VLLM) serve $(QWEN) --served-model-name qwen-local --host 127.0.0.1 --port 8000 --max-model-len 4096 --max-num-seqs 2 --gpu-memory-utilization 0.3

VLLM ?= vllm
QWEN ?= Qwen/Qwen3-0.6B

.PHONY: release-check
release-check: test
	$(PY) check_release.py $(CONFIG)

.PHONY: smoke
smoke: init
	docker compose up -d --wait db
	$(PY) smoke.py
