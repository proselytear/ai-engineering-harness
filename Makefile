DC = docker compose
RUN = $(DC) run --rm
FEATURE ?= HE-100
export FEATURE
export PROJECT
SECURITY_JOBS = policy-test policy-demo vault-demo access-test secured-run
.PHONY: up init doctor smoke build run project-check security-up $(SECURITY_JOBS) agents-up memory-up inference-up observability-up observe up-full ps logs down test
up: project-check run
init build:
	$(DC) build harness
project-check doctor:
	$(RUN) --build harness validate --project /project
run:
	$(RUN) --build harness
smoke: project-check run
	$(RUN) --build harness status --project /project
security-up:
	$(DC) --profile security up -d --wait opa access-db vault
$(SECURITY_JOBS):
	$(RUN) --build $@
agents-up:
	$(RUN) hermes --version
	$(RUN) --build beads ready
memory-up:
	$(DC) up -d --wait hindsight
inference-up:
	$(DC) up -d --wait ollama
observability-up:
	$(DC) --profile observability up -d --wait collector grafana
	$(RUN) telemetry-ready
observe: security-up observability-up
	$(RUN) --build observed
up-full: up security-up observability-up inference-up memory-up agents-up
ps:
	$(DC) ps -a
logs:
	$(DC) logs --tail 80
down:
	$(DC) --profile "*" down
test:
	$(DC) run --rm --build --entrypoint python3 -v ./observability:/opt/platform/observability:ro -v ./tests:/opt/platform/tests:ro -v ./examples:/opt/platform/examples:ro harness -B -m unittest discover

.PHONY: access-trace
access-trace: security-up observability-up access-test
	$(RUN) audit-export

.PHONY: agent-demo memory-demo
agent-demo:
	$(RUN) --build agent-demo
memory-demo:
	$(RUN) memory-demo
