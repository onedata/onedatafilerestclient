# the directory of the import package
PKG := onedatafilerestclient
# the repo's name; it names the junit file
REPO := onedatafilerestclient
# the distribution's name on PyPI
PYPI_NAME := onedatafilerestclient

# the test master's image; the tests run in it against a one-env deployment
TEST_IMAGE := docker.onedata.org/python_static_analyser:v9
# Bamboo tests on the oldest Python the package supports, a developer on 3.12;
# `make test TEST_PYTHON=3.13` picks another
TEST_PYTHON ?= $(if $(bamboo_planRepository_branchName),3.10,3.12)

.DEFAULT_GOAL := help
.PHONY: help sync submodules uv-version format format-check static-analysis type-check lint \
	test test-with-clean test-without-clean check dist pypi_check pypi_upload assert_uploaded clean

bold := $(shell tput bold 2>/dev/null)
normal := $(shell tput sgr0 2>/dev/null)
blue := $(shell tput setaf 4 2>/dev/null)

define print_target
	@echo ""
	@echo "$(blue)$(bold)$@:$(normal)"
endef

define run_tests
	./ct_run.py --verbose --image $(TEST_IMAGE) --onenv-config tests/test_env_config.yaml $1 \
		--python-args "-m uv run --frozen --python $(TEST_PYTHON) pytest -s -x --cov=$(PKG) \
		--cov-report=term-missing --junitxml=$(REPO)-tests-results.xml tests"
endef

# `make help` lists the targets: a `##@ section` line opens a group, and the text
# after `##` on a target's line describes it.
help:
	@awk 'BEGIN{FS=":.*## "} /^##@ /{printf "\n%s:\n",substr($$0,5)} /^[a-z][a-zA-Z0-9_-]*:.*## /{printf "  %-20s %s\n",$$1,$$2}' $(MAKEFILE_LIST)

##@ dev

sync: ## create or update .venv (uv sync)
	$(call print_target)
	uv sync

submodules: ## fetch bamboos and one-env, which the tests' deployment needs
	$(call print_target)
	git submodule sync --recursive ${submodule}
	git submodule update --init --recursive ${submodule}

uv-version: ## print uv's version, so that a CI agent's shows in the build log
	@uv --version

##@ checks

format: ## ruff: apply the fixes, then format
	$(call print_target)
	uv run ruff check --fix --exit-zero .
	uv run ruff format .

format-check: ## ruff format --check
	$(call print_target)
	uv run ruff format --check .

static-analysis: ## ruff check
	$(call print_target)
	uv run ruff check .

type-check: ## mypy
	$(call print_target)
	uv run mypy $(PKG)

lint: uv-version format-check static-analysis type-check ## format-check + static-analysis + type-check
	@:

test: test-with-clean ## the tests, against a one-env deployment made for them
	@:

test-with-clean: uv-version ## deploy one-env, run the tests, clean the deployment
	$(call print_target)
	$(call run_tests)

test-without-clean: uv-version ## as test-with-clean, but keep the deployment
	$(call print_target)
	$(call run_tests,--no-clean)

check: lint test ## lint + test
	@:

##@ release

dist: ## build the wheel and the source distribution into dist/
	$(call print_target)
	rm -rf dist
	uv build

pypi_check: dist ## check the distributions with twine
	$(call print_target)
	uvx twine check dist/*

pypi_upload: pypi_check ## upload the distributions to PyPI with twine (~/.pypirc)
	$(call print_target)
	uvx twine upload --verbose dist/*

assert_uploaded: ## fail unless the package's version is on PyPI
	$(call print_target)
	@VERSION=$$(sed -nE 's/^__version__ = "([^"]+)"/\1/p' $(PKG)/__init__.py); \
	echo "Version: $$VERSION"; \
	echo "$(PYPI_NAME)==$$VERSION" | uv pip compile --no-deps --quiet --no-header - || \
	(echo "Version $$VERSION of $(PYPI_NAME) is NOT available on PyPI."; exit 1)

##@ housekeeping

clean: ## remove the tools' caches, and what a build or a test run left
	rm -rf build dist *.egg-info .ruff_cache .mypy_cache .pytest_cache .coverage $(REPO)-tests-results.xml
	@find . -name __pycache__ -type d -prune -not -path "./bamboos/*" -not -path "./one-env/*" \
		-exec rm -rf {} + 2>/dev/null || true
