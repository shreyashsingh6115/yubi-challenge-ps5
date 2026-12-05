PY ?= python3
VENV := .venv
export PYTHONPATH := src

.PHONY: run test bench verify fresh docker clean

# Single command required by the challenge: no install step, standard library only.
run:
	$(PY) -m pms run --data data/sample --out output

# Out-of-sample run on a market nobody has seen: make fresh SEED=123
SEED ?= 424242
fresh:
	$(PY) -m pms run --seed $(SEED) --out output

verify:
	$(PY) -m pms verify --data data/sample --ledger output/ledger.jsonl

$(VENV)/.ok: requirements-dev.lock
	$(PY) -m venv $(VENV)
	$(VENV)/bin/pip install -q --require-hashes -r requirements-dev.lock
	touch $@

test: $(VENV)/.ok
	$(VENV)/bin/python -m pytest -q

bench:
	$(PY) -m pms bench --seeds 20 --out output

docker:
	docker build -t yubi-pms . && docker run --rm yubi-pms
	docker build --target test .

clean:
	rm -rf $(VENV) output .pytest_cache .hypothesis
