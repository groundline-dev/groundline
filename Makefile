.PHONY: setup dev db test-fast test-api test-db test-live check fix core-check generate-sdk sdk-check sdk-install-check docker-build docker-run docker-smoke https-smoke \
	aws-https-smoke aws-upgrade-smoke infra-check aws-up aws-upgrade aws-settings aws-project aws-deploy aws-smoke aws-smoke-live aws-key aws-status aws-reset-deadline aws-destroy

setup:
	uv sync
	git config core.hooksPath .githooks

dev:
	uv run fastapi dev

# Only Postgres, from compose.yaml, for `make dev` and the database tests.
db:
	docker compose up --detach --wait postgres

# Every test except those for test-db and test-live, with fakes in place of
# Postgres and Claude. Needs nothing running, costs nothing; make check runs it too.
test-fast:
	uv run pytest

# Offline API scenarios; optional pytest flags include --junitxml=PATH.
test-api:
	uv run pytest -v tests/test_health.py $(wildcard tests/test_api_*.py) $(PYTEST_ARGS)

# The database tests, against the Postgres from compose.yaml (started first).
test-db: db
	uv run pytest -m db

# The live tests call the real Anthropic API and cost money.
test-live:
	uv run pytest -m live -s

# Read-only: lint, types, secrets, the large-file check and the tests that need nothing
# running. CI also runs test-db, docker-smoke, core-check, sdk-check,
# sdk-install-check and infra-check.
check:
	uv run pre-commit run --all-files
	uv run pre-commit run secrets-tracked --hook-stage manual --all-files
	uv run pytest

fix:
	uv run ruff check --fix
	uv run ruff format

# Install groundline-core with no extras, with pip and with uv pip, and check that
# the library loads without the server or CLI packages. Builds the wheel; CI runs it.
core-check:
	scripts/core-install-check

# Rebuild the SDK's generated code from the API as it is now: writes
# packages/groundline-client/openapi.json, then the code in _generated/. Run it
# after changing the API, and commit the changed files.
generate-sdk:
	scripts/generate-sdk

# Regenerate the SDK into a temporary folder and fail if it differs from the
# files on disk. It changes nothing in the working tree. CI runs it too.
sdk-check:
	@tmp="$$(mktemp -d)"; trap 'rm -rf "$$tmp"' EXIT; \
	package=packages/groundline-client; \
	scripts/generate-sdk "$$tmp" \
		|| { echo "sdk-check: couldn't generate the SDK (see the error above)."; exit 1; }; \
	diff -u "$$package/openapi.json" "$$tmp/openapi.json" \
	&& diff -ru -x __pycache__ -x .ruff_cache \
		"$$package/src/groundline_client/_generated" "$$tmp/_generated" \
	|| { echo "sdk-check: the SDK is out of date. Run make generate-sdk and commit the result."; exit 1; }

# Install the built SDK into clean environments, with pip and with uv pip, and
# check that it brings no pipeline, Anthropic or server packages. CI runs it.
sdk-install-check:
	scripts/sdk-install-check

# The app image, built from the Dockerfile (see DEVELOPMENT.md).
IMAGE ?= groundline:dev

docker-build:
	docker build --tag $(IMAGE) .

# The whole stack from compose.yaml: Postgres, setup, then the app.
docker-run:
	docker compose up --build

# Build the image, then start the Compose stack and smoke-test it.
docker-smoke: docker-build
	scripts/docker-smoke-test

# Real local ACME issuance/renewal/recovery; no AWS or public CA calls.
https-smoke:
	scripts/https-smoke-test

# Formatting, validation and tests of the Terraform in infra/ and infra/data/,
# against a mock AWS provider: no AWS credentials, nothing created. Needs
# Terraform; CI runs it.
infra-check:
	terraform -chdir=infra fmt -check -recursive
	for root in infra infra/data; do \
	  terraform -chdir=$$root init -input=false && \
	  terraform -chdir=$$root validate && \
	  terraform -chdir=$$root test || exit 1; \
	done

# Your AWS test deployment (see DEVELOPMENT.md, "Deploying to AWS"). It costs money
# while it runs: make aws-destroy when you're done.

# Deploys the first time, and upgrades every time after: a lasting deployment to
# the latest main, a disposable one to your branch. Then runs aws-smoke.
aws-up:
	scripts/aws-up

# Deploys one commit to the running deployment, newer or older: TO=<commit>.
# make aws-up upgrades to the latest.
aws-upgrade:
	scripts/aws-upgrade $(if $(TO),--to "$(TO)")

# Changes a running deployment's email alerts, budget alert or access, keeping
# the commit it runs, its data and its address.
aws-settings:
	scripts/aws-settings

# Chooses the AWS project the other aws-* targets act on, in the browser.
aws-project:
	scripts/aws-project

# The step aws-up, aws-upgrade and aws-settings run. On its own, it deploys the
# commit you have checked out, or REF=<commit>, saying what will change first.
aws-deploy:
	scripts/aws-deploy

# Checks the server from here without calling Claude.
aws-smoke:
	scripts/aws-smoke-test

# Existing HTTPS deployment; RESTART=caddy or host opts into confirmed interruptions.
aws-https-smoke:
	scripts/aws-https-smoke-test $(if $(RESTART),--restart "$(RESTART)")

# Upgrades your running deployment to REF in place, and checks it kept its API
# keys, server, address and HTTPS certificate.
aws-upgrade-smoke:
	scripts/aws-upgrade-smoke-test

# Also sends one real commission check, which costs under a cent.
aws-smoke-live:
	scripts/aws-smoke-test --live

# Creates an API key on the server and prints it, or revokes one with REVOKE=<ID>.
aws-key:
	scripts/aws-key $(if $(REVOKE),--revoke $(REVOKE))

# Shows when the server terminates itself, or reminds you to destroy what's left.
aws-status:
	scripts/aws-status

# Moves the deadline to auto_terminate_hours from now, or to HOURS=n hours.
aws-reset-deadline:
	scripts/aws-reset-deadline $(HOURS)

# DATA=delete also deletes a lasting deployment's data volume, address and
# snapshot, once you've typed its name; without it, they stay for make aws-up.
aws-destroy:
	scripts/aws-destroy $(if $(DATA),--data "$(DATA)")
