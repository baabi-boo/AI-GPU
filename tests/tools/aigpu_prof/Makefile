# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/tools/aigpu_prof
export PYTHONPATH := $(VORTEX_HOME)
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: run dxa
run:
	python3 -m unittest discover -s "$(SRC)" -p 'test_*.py'

dxa:
	@test "$(XLEN)" = 64 && test "$(PROFILE)" = "aigpu-b2-tile"
	@test -n "$(MODEL)" && test -n "$(CLIENT)" && test -n "$(OUT)"
	python3 "$(SRC)/live_dxa.py" --client "$(CLIENT)" --model "$(MODEL)" --out "$(OUT)"

.PHONY: streams
streams:
	@test "$(XLEN)" = 64 && test "$(PROFILE)" = "aigpu-b2-tile"
	@test -n "$(MODEL)" && test -n "$(OUT)"
	python3 "$(SRC)/native_dxa.py" --model "$(MODEL)" --out "$(OUT)"

.PHONY: collect
collect:
	@test -n "$(PMU_BUILD)" && test -n "$(OUT)"
	python3 "$(SRC)/live_pmu.py" --build "$(PMU_BUILD)" --out "$(OUT)"
