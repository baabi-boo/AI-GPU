# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/ccl
CCL := $(ROOT_DIR)/sw/ccl
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(CCL)/$(OUT)/libaigpu_ccl.a
RT := $(ROOT_DIR)/sw/runtime_b2
HOST := $(RT)/$(OUT)/libaigpu_b2.a
ADAPTER := $(RT)/ccl/$(OUT)/libaigpu_b2_ccl.a
TESTS := encoding topology collectives participant tensor runtime
BINS := $(addprefix $(OUT)/test_,$(TESTS))
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -I$(VORTEX_HOME)/sw/ccl/include
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CXXFLAGS += -O2
endif

.PHONY: all library check
all: $(BINS)

library:
	$(MAKE) -C $(CCL)

$(LIB): library
	@test -f $@

.PHONY: runtime
runtime:
	$(MAKE) -C $(RT)
	$(MAKE) -C $(RT)/ccl

$(HOST) $(ADAPTER): runtime
	@test -f $@

$(OUT)/test_runtime: $(SRC)/test_runtime.cpp $(SRC)/check.hpp $(ADAPTER) $(LIB) $(HOST) Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -I$(VORTEX_HOME)/sw/runtime_b2/include -MMD -MP $< \
	  $(ADAPTER) $(LIB) $(HOST) -o $@

$(OUT)/test_%: $(SRC)/test_%.cpp $(SRC)/check.hpp $(LIB) Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP $< $(LIB) -o $@

check: all
	@set -e; for test in $(BINS); do timeout 150s ./$$test; done

-include $(addsuffix .d,$(BINS))
