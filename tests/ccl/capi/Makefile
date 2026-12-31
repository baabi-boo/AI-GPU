# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/ccl/capi
CCL := $(VORTEX_HOME)/sw/ccl
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(ROOT_DIR)/sw/ccl/capi/$(OUT)/libaigpu_ccl.so
TEST := $(OUT)/test_api
CFLAGS += -std=c17 -pthread -Wall -Wextra -Wpedantic -Werror -I$(CCL)/include
PYTHON ?= python3
ifneq ($(strip $(SANITIZE)),)
CFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CFLAGS += -O2
endif

.PHONY: all library check check-c check-python
all: $(TEST)

library:
	$(MAKE) -C $(ROOT_DIR)/sw/ccl/capi

$(LIB): library
	@test -f $@

$(TEST): $(SRC)/test_api.c $(LIB) Makefile
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -MMD -MP $< -L$(dir $(LIB)) -laigpu_ccl -o $@

check-c: all
	LD_LIBRARY_PATH="$(dir $(LIB)):$$LD_LIBRARY_PATH" timeout 120s ./$(TEST)

check-python: $(LIB)
	PYTHONPATH="$(CCL)/python:$$PYTHONPATH" AIGPU_CCL_LIBRARY="$(LIB)" \
	  timeout 180s $(PYTHON) -B -W error -m unittest discover -s $(SRC) -p 'test_*.py'

check: check-c $(if $(SANITIZE),,check-python)

-include $(TEST).d
