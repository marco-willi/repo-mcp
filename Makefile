#################################################################################
# GLOBALS                                                                       #
#################################################################################

ifneq (,$(wildcard ./.env))
    include .env
    export
endif

CONFIG ?= examples/repo-mcp.yaml

#################################################################################
# COMMANDS                                                                      #
#################################################################################

.PHONY: help
help: ## Show all available commands
	@# firstword, not $(MAKEFILE_LIST): `include .env` above adds .env to that
	@# list, and grep over two files prefixes every match with "Makefile:",
	@# which awk then reports as the target name for every single target.
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(firstword $(MAKEFILE_LIST)) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

##### DEVELOPMENT

.PHONY: install
install: ## Install dependencies (uv)
	uv sync

.PHONY: tests
tests: ## Run tests
	uv run pytest tests/

.PHONY: lint
lint: ## Lint and check formatting
	uv run ruff check src tests examples
	uv run ruff format --check src tests examples

.PHONY: typecheck
typecheck: ## Type-check the package (mypy --strict)
	uv run mypy

.PHONY: check
check: lint typecheck tests ## Lint, type-check and test

.PHONY: secrets
secrets: ## Scan the working tree for secrets (gitleaks via pre-commit)
	uv run pre-commit run gitleaks --all-files

##### RUN

.PHONY: validate
validate: ## Validate a config (CONFIG=examples/repo-mcp.yaml)
	uv run repo-mcp validate --config $(CONFIG)

.PHONY: serve
serve: ## Serve a config on loopback (CONFIG=examples/repo-mcp.yaml)
	uv run repo-mcp serve --config $(CONFIG)

##### DOCKER (run on the Docker host)

.PHONY: docker-build
docker-build: ## Build the generic sidecar image
	docker build -f deployment/Dockerfile -t repo-mcp:local .
