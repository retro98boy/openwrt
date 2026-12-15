DOCKER ?= docker
DOCKER_IMAGE ?= retro98boy/openwrt-dev
DOCKER_IMAGE_TAG ?= latest
IMAGE := $(DOCKER_IMAGE):$(DOCKER_IMAGE_TAG)
TTY := $(shell test -t 0 && test -t 2 && echo -it)
RUN = $(DOCKER) run $(TTY) --init --rm -e TERMINFO=/usr/share/terminfo \
	-e PYTHONDONTWRITEBYTECODE=1 -v "$(CURDIR):/workspace" -u 1000:1000 $(IMAGE)
PYTHON = $(RUN) python3 -u

.PHONY: help image list feeds configure build compile collect

help:
	@echo 'Usage: make -f custom-build/docker-run.mk <command> [TARGET=rockchip/armv8]'
	@echo 'Commands: image, list, feeds'
	@echo 'Commands requiring TARGET: configure, build, compile, collect'

image:
	$(DOCKER) build -t $(IMAGE) custom-build

list:
	@$(PYTHON) custom-build/configure.py --list

feeds:
	@$(PYTHON) custom-build/build.py feeds

configure:
	@$(PYTHON) custom-build/configure.py "$(TARGET)"

build compile:
	@$(PYTHON) custom-build/build.py $@ "$(TARGET)" $(if $(JOBS),--jobs "$(JOBS)") $(if $(filter 1,$(FRESH)),--fresh)

collect:
	@$(PYTHON) custom-build/release.py collect "$(TARGET)"

%:
	@$(RUN) $*
