#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

# Trino with the catalogs of catalog/: CData catalogs, each on a CData JDBC driver of drivers/, Databricks and Snowflake. Needs .env.
.PHONY: start stop down logs image dev check validate catalog registry

REPO := $(abspath ../..)
WEBAPP := $(REPO)/core/trino-web-ui/src/main/resources/webapp
VERSION := $(shell sed -n 's:.*<version>\(.*-SNAPSHOT\)</version>.*:\1:p' $(REPO)/pom.xml | head -1)
# The image that image layers the jars on, and the image it produces
BASE_IMAGE ?= trino-with-cdata:local
WORKBENCH_IMAGE ?= trino-with-cdata:workbench

# Modules trino-main is compiled against. They are copied from the local Maven repository together with it,
# because a newer trino-main does not start with the older ones of BASE_IMAGE
SERVER_LIBS := trino-array trino-cache trino-client trino-geospatial-toolkit trino-grammar trino-json trino-matching \
	trino-memory-context trino-parser trino-plugin-toolkit trino-server-main trino-spi

# Number of workers to start next to the coordinator
WORKERS ?= 0
# Catalog checked by validate, and where its report is written
CATALOG ?= zendesk
REPORTS ?= $(REPO)/research/cdata/validation

# Does every step that is needed, in order: checks .env and Docker, builds WORKBENCH_IMAGE when .env names it and it
# does not exist yet (make image), starts Trino and waits until every catalog of catalog/ is loaded, then runs make check.
# TRINO_IMAGE from the environment or Make overrides .env; otherwise Compose uses .env.
# When Trino does not come up, the errors of its log are printed.
RUN_IMAGE = $(or $(TRINO_IMAGE),$(shell sed -n 's/^TRINO_IMAGE=//p' .env 2>/dev/null))
start:
	@echo "== 1/4 Checking .env and Docker"
	@test -f .env || { echo "No .env: copy .env.example to .env and fill it in"; exit 1; }
	@docker info >/dev/null 2>&1 || { echo "Docker is not running"; exit 1; }
	@echo "== 2/4 Image $(RUN_IMAGE)"
	@if docker image inspect "$(RUN_IMAGE)" >/dev/null 2>&1; then echo "exists"; \
	elif [ "$(RUN_IMAGE)" = "$(WORKBENCH_IMAGE)" ]; then echo "not built yet, building it"; $(MAKE) image; \
	else echo "Image $(RUN_IMAGE) not found. Set TRINO_IMAGE=$(WORKBENCH_IMAGE) in .env to have it built"; exit 1; fi
	@echo "== 3/4 Starting Trino"
	@docker compose $(if $(filter-out 0,$(WORKERS)),--profile workers) up --build --detach --wait $(if $(filter-out 0,$(WORKERS)),--scale worker=$(WORKERS)) || { \
		echo "Trino did not start. Errors of its log:"; \
		docker compose logs --no-log-prefix trino 2>&1 | grep -E 'ERROR|Exception in|Caused by|Unresolved' | head -10; \
		echo "Full log: make logs. To rebuild the image from this checkout: make image"; \
		exit 1; }
	@echo "== 4/4 Checking the UI and every catalog"
	@bin/check.sh
	@echo "Trino is up: http://localhost:8080/ui  (SQL workbench: http://localhost:8080/ui/workbench)"

# Checks a running stack at any time: container, Web UI, SQL workbench, and one read-only SHOW SCHEMAS per catalog of catalog/
check:
	@bin/check.sh

# Stops and removes everything this directory started: coordinator, workers, the network, and what an interrupted make image left behind.
# Images and .env stay.
stop down:
	docker compose --profile workers down --remove-orphans
	@kill -0 "$$(cat .workbench/pid 2>/dev/null)" 2>/dev/null || { docker rm -f trino-image-check >/dev/null 2>&1; rm -rf .workbench; }

# Runs the read-only validation queries on a running catalog and writes a report, for example:
#   make validate CATALOG=zendesk TABLE=zendesk.tickets
validate:
	@mkdir -p "$(REPORTS)"
	bin/validate.sh "$(CATALOG)" "$(TABLE)" | tee "$(REPORTS)/$(CATALOG).md"

# Writes catalog/<name>.properties for a driver of the registry, and prints the variables to add
# to .env, for example: make catalog SOURCE=salesforce
catalog:
	python3 bin/registry.py catalog "$(SOURCE)"

# Regenerates research/cdata/inventory.md from the registry
registry:
	python3 bin/registry.py inventory > "$(REPO)/research/cdata/inventory.md"

logs:
	docker compose logs --follow trino

# Rebuilds the Web UI (with the SQL workbench), the server jar, the cdata plugin jar and the databricks, salesforce and snowflake plugins from this
# checkout, and layers them
# on BASE_IMAGE. This is a shortcut for local work that is only valid while BASE_IMAGE was built from
# the same Trino version: the full build is ./mvnw install followed by core/docker/build.sh.
# Needs bun for the Web UI build; Maven runs in a JDK container, so no local JDK is needed.
# Each module is built on its own, so that the others are taken as JARs from the local Maven repository.
# Built together with -pl, Maven takes them from their target/classes folders, which a plugin cannot be packaged from.
# clean: an IDE that compiles into target/classes leaves classes there that fail at startup ("Unresolved compilation problem").
# Only one build at a time: two builds share .workbench and the target folders, and break each other.
# The new image is started once before it replaces WORKBENCH_IMAGE, so a build that does not start leaves the working image alone.
# The start is read from the log: the health check of the base image needs curl, which the image does not have.
image:
	@if kill -0 "$$(cat .workbench/pid 2>/dev/null)" 2>/dev/null; then echo "Another make image is running (pid $$(cat .workbench/pid)). Wait until it has finished"; exit 1; fi
	@command -v bun >/dev/null || { echo "bun is needed for the Web UI build: https://bun.sh"; exit 1; }
	@docker image inspect "$(BASE_IMAGE)" >/dev/null 2>&1 || { echo "Base image $(BASE_IMAGE) not found. Build it with ./mvnw install and core/docker/build.sh, or set BASE_IMAGE"; exit 1; }
	rm -rf .workbench && mkdir -p .workbench/lib && echo $$PPID > .workbench/pid
	cd "$(WEBAPP)" && bun install --frozen-lockfile && bun run build
	docker run --rm -e DEBIAN_FRONTEND=noninteractive -v "$(REPO)":/w -v trino-cdata-m2:/root/.m2 -w /w eclipse-temurin:25-jdk bash -c \
		'apt-get update -qq >/dev/null && apt-get install -y -qq git >/dev/null && git config --global --add safe.directory /w && \
		rm -rf core/trino-web-ui/target/classes/webapp && \
		for module in core/trino-web-ui core/trino-main plugin/trino-cdata plugin/trino-databricks plugin/trino-salesforce plugin/trino-snowflake; do \
			./mvnw -nsu -B -q -f $$module/pom.xml clean package -Dmaven.test.skip=true -Dair.check.skip-all=true -Dskip.bun -Dskip.installbun || exit 1; \
		done && \
		for module in $(SERVER_LIBS); do \
			cp /root/.m2/repository/io/trino/$$module/$(VERSION)/$$module-$(VERSION).jar docker/cdata/.workbench/lib/io.trino_$$module-$(VERSION).jar || exit 1; \
		done && \
		classfile=$$(ls /root/.m2/repository/io/airlift/classfile/*/classfile-*.jar | grep -v sources | sort -V | tail -1) && \
		cp "$$classfile" docker/cdata/.workbench/lib/io.airlift_$$(basename "$$classfile")'
	cp "$(REPO)/core/trino-main/target/trino-main-$(VERSION).jar" "$(REPO)/core/trino-web-ui/target/trino-web-ui-$(VERSION).jar" "$(REPO)/plugin/trino-cdata/target/trino-cdata-$(VERSION).jar" .workbench/
	for plugin in databricks salesforce snowflake; do unzip -q "$(REPO)/plugin/trino-$$plugin/target/trino-$$plugin-$(VERSION).zip" -d .workbench && mv ".workbench/trino-$$plugin-$(VERSION)" ".workbench/$$plugin" || exit 1; done
	printf 'FROM %s\nCOPY --chown=trino:trino lib/ /usr/lib/trino/lib/\nCOPY --chown=trino:trino trino-main-$(VERSION).jar /usr/lib/trino/lib/io.trino_trino-main-$(VERSION).jar\nCOPY --chown=trino:trino trino-web-ui-$(VERSION).jar /usr/lib/trino/lib/io.trino_trino-web-ui-$(VERSION).jar\nCOPY --chown=trino:trino trino-cdata-$(VERSION).jar /usr/lib/trino/plugin/cdata/trino-cdata-$(VERSION).jar\nCOPY --chown=trino:trino databricks/ /usr/lib/trino/plugin/databricks/\nCOPY --chown=trino:trino salesforce/ /usr/lib/trino/plugin/salesforce/\nCOPY --chown=trino:trino snowflake/ /usr/lib/trino/plugin/snowflake/\nRUN printf "%%s\\n" --add-opens=java.base/java.nio=ALL-UNNAMED --sun-misc-unsafe-memory-access=allow >> /etc/trino/jvm.config\n' "$(BASE_IMAGE)" \
		| docker build -t "$(WORKBENCH_IMAGE)-candidate" -f - .workbench
	rm -rf .workbench
	@docker rm -f trino-image-check >/dev/null 2>&1; docker run --detach --name trino-image-check "$(WORKBENCH_IMAGE)-candidate" >/dev/null
	@echo "Starting the new image once to check it"; i=0; \
	until docker logs trino-image-check 2>&1 | grep -q 'SERVER STARTED'; do \
		i=$$((i+1)); \
		if [ $$i -gt 90 ] || [ "$$(docker inspect -f '{{.State.Running}}' trino-image-check)" != true ]; then \
			echo "The new image does not start, $(WORKBENCH_IMAGE) is left unchanged. Errors of its log:"; \
			docker logs trino-image-check 2>&1 | grep -E 'ERROR|Exception in|Caused by|Unresolved' | head -10; \
			echo "If an IDE compiles this checkout in the background (Java auto build), switch that off and run make image again"; \
			docker rm -f trino-image-check >/dev/null; exit 1; \
		fi; \
		sleep 2; \
	done
	@docker rm -f trino-image-check >/dev/null
	docker tag "$(WORKBENCH_IMAGE)-candidate" "$(WORKBENCH_IMAGE)" && docker rmi "$(WORKBENCH_IMAGE)-candidate" >/dev/null
	@echo "Built $(WORKBENCH_IMAGE). Start it: make start (TRINO_IMAGE in .env must name it)"

# Builds the image with the current Web UI and starts Trino on it
dev: image
	TRINO_IMAGE="$(WORKBENCH_IMAGE)" $(MAKE) start
	$(MAKE) check
