PYTHON ?= python3
VENV := .venv
VENV_PY := $(VENV)/bin/python
KIND_CLUSTER ?= kueue-demo

.DEFAULT_GOAL := help

.PHONY: help
help: ## Show this help
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

$(VENV_PY): requirements-dev.txt
	$(PYTHON) -m venv $(VENV)
	$(VENV_PY) -m pip install --quiet --upgrade pip
	$(VENV_PY) -m pip install --quiet -r requirements-dev.txt
	@touch $(VENV_PY)

.PHONY: install
install: $(VENV_PY) ## Create .venv with the test dependencies

.PHONY: test
test: $(VENV_PY) ## Run the offline test suite (needs bash and jq)
	$(VENV_PY) -m pytest

.PHONY: lint
lint: $(VENV_PY) ## Lint YAML and check that deploy/helm-values.yaml is current
	$(VENV_PY) -m yamllint .
	$(VENV_PY) scripts/render_helm_values.py --check

.PHONY: check
check: lint test ## Everything CI would run

.PHONY: helm-values
helm-values: $(VENV_PY) ## Regenerate deploy/helm-values.yaml
	$(VENV_PY) scripts/render_helm_values.py

.PHONY: cluster
cluster: ## Create a local kind cluster for the scenarios
	kind get clusters | grep -qx '$(KIND_CLUSTER)' || kind create cluster --name $(KIND_CLUSTER)

.PHONY: scenarios
scenarios: $(VENV_PY) ## List the failure scenarios
	$(VENV_PY) scripts/scenario.py list

.PHONY: scenario-up
scenario-up: $(VENV_PY) ## Reproduce a scenario: make scenario-up S=290
	@test -n "$(S)" || (echo "usage: make scenario-up S=<number>" && exit 1)
	$(VENV_PY) scripts/scenario.py up $(S)

.PHONY: scenario-down
scenario-down: $(VENV_PY) ## Remove a scenario: make scenario-down S=290
	@test -n "$(S)" || (echo "usage: make scenario-down S=<number>" && exit 1)
	$(VENV_PY) scripts/scenario.py down $(S)
