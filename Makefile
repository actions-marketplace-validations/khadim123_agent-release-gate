.PHONY: help install test test-fast demo validate check clean build

PYTHON ?= python
DEMO_OUT ?= $(CURDIR)/build/demo

help:
	@echo "make install   - editable install with test/dev tooling (needs network for build backend)"
	@echo "make test      - run the full unittest suite (includes seeded-fault demo)"
	@echo "make demo      - write demo evidence to $(DEMO_OUT)"
	@echo "make validate  - validate the example gate configuration"
	@echo "make check     - byte-compile all sources"
	@echo "make build     - build wheel and sdist into dist/"
	@echo "make clean     - remove caches and build outputs"

install:
	$(PYTHON) -m pip install -e ".[dev]"

test:
	$(PYTHON) -m unittest discover -s tests -v

demo:
	$(PYTHON) examples/restaurant-agent/demo.py --output-dir "$(DEMO_OUT)"

validate:
	$(PYTHON) -m release_gate validate --gate examples/restaurant-agent/gate.yaml --require-baseline

check:
	$(PYTHON) -m compileall -q release_gate examples scripts tests
	$(PYTHON) scripts/check_repo.py

build: clean
	$(PYTHON) -m build

clean:
	$(PYTHON) -c "import shutil, pathlib; [shutil.rmtree(p, ignore_errors=True) for p in ['build', 'dist', '.release-gate', 'examples/restaurant-agent/.release-gate'] + [str(x) for x in pathlib.Path('.').rglob('__pycache__')]]"
