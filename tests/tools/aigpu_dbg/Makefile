# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/tools/aigpu_dbg
export PYTHONPATH := $(VORTEX_HOME)
export PYTHONDONTWRITEBYTECODE := 1

.PHONY: run elf native
run:
	python3 -m unittest discover -s "$(SRC)" -p 'test_*.py'

elf:
	python3 "$(SRC)/linked.py" --gcc "$(RISCV_TOOLCHAIN_PATH)/bin/$(RISCV_PREFIX)-gcc" \
		--llvm "$(LLVM_PATH)/bin"

native:
	@test -n "$(TRACE)" && test -n "$(IMAGE)"
	python3 "$(SRC)/native.py" "$(TRACE)" "$(IMAGE)"
