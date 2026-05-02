.PHONY: up down logs certs clean ps shell-server shell-db preflight

# ─── First-install / full pipeline ───────────────────────────
#  make up  →  preflight → certs → build & start all services
#              emqx-setup container runs automatically inside compose
#              and bootstraps MQTT users + TimescaleDB connector/rule.
up: preflight certs
	docker compose up -d --build
	@echo ""
	@echo "  Stack is starting — initial boot takes ~30s."
	@echo ""
	@echo "  EMQX Dashboard  → http://localhost:18083  (admin / see .env)"
	@echo "  FastAPI Docs    → http://localhost:8000/docs"
	@echo "  Grafana         → http://localhost:3000   (admin / see .env)"
	@echo "  Prometheus      → http://localhost:9090"
	@echo ""
	@echo "  Run 'make ps' to check container health."
	@echo "  Run 'make logs' to follow all logs."
	@echo ""

down:
	docker compose down

restart: preflight
	docker compose down && docker compose up -d --build

logs:
	docker compose logs -f --tail=100

logs-server:
	docker compose logs -f server --tail=200

logs-emqx:
	docker compose logs -f emqx emqx-setup --tail=100

ps:
	docker compose ps

# ─── Pre-flight validation ────────────────────────────────────
#  Checks: Docker running, openssl available, .env present & complete
preflight:
	@bash scripts/preflight.sh

# ─── TLS certificate generation ───────────────────────────────
certs:
	@if [ ! -f certs/ca.crt ]; then \
		echo "Generating TLS certificates..."; \
		bash certs/gen-certs.sh; \
	else \
		echo "Certificates already exist, skipping."; \
	fi

certs-force:
	bash certs/gen-certs.sh

# ─── Debug shells ─────────────────────────────────────────────
shell-server:
	docker compose exec server bash

shell-db:
	docker compose exec timescaledb psql -U reteq -d reteq

emqx-console:
	docker compose exec emqx emqx remote_console

# ─── Clean ────────────────────────────────────────────────────
clean:
	docker compose down -v --remove-orphans
	@echo "All containers and volumes removed."

clean-certs:
	rm -f certs/ca.* certs/server.* certs/ca-key.pem

# ─── Device Simulator ────────────────────────────────────────
#  Pushes fake ESP32 payloads to EMQX (plain TCP 1883 by default).
#  All flags are optional — runs 2 simulated devices at 2s intervals.
#
#  Targets:
#    make sim          — plain TCP (1883), 2 devices, 2s interval
#    make sim-tls      — TLS (8883) using certs/ca.crt
#    make sim-fast     — plain TCP, 0.5s interval, higher anomaly rate
#
#  Pass any extra args:
#    make sim ARGS="--devices esp32-reteq-sim-001 --interval 5 --count 20"
#
ARGS ?=
_SIM_CMD = cd firmware/simulator && \
	pip show paho-mqtt >/dev/null 2>&1 || pip install -q -r requirements.txt && \
	python sim.py

sim:
	$(_SIM_CMD) $(ARGS)

sim-tls:
	$(_SIM_CMD) --tls --port 8883 $(ARGS)

sim-fast:
	$(_SIM_CMD) --interval 0.5 --anomaly 0.15 $(ARGS)

# ─── Quick API tests ──────────────────────────────────────────
test-api:
	@echo "── Health ──────────────────────────────────────"
	curl -s http://localhost:8000/api/v1/health | python3 -m json.tool
	@echo "\n── Latest readings ─────────────────────────────"
	curl -s http://localhost:8000/api/v1/readings/latest | python3 -m json.tool
	@echo "\n── Devices ─────────────────────────────────────"
	curl -s http://localhost:8000/api/v1/devices | python3 -m json.tool
