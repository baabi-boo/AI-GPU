# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/runtime_b2
RUNTIME_DIR := $(ROOT_DIR)/sw/runtime_b2
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(RUNTIME_DIR)/$(OUT)/libaigpu_b2.a
TESTS := test_streams test_memory test_graph test_tensor test_vmm test_managed test_profile
BINARIES := $(addprefix $(OUT)/,$(TESTS))
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -I$(VORTEX_HOME)/sw/runtime_b2/include
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CXXFLAGS += -O2
endif

.PHONY: all run runtime
all: $(BINARIES)

runtime:
	$(MAKE) -C $(RUNTIME_DIR)

$(LIB): runtime
	@test -f $@

$(OUT)/test_%: $(SRC)/test_%.cpp $(LIB) Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP $< $(LIB) -o $@

run: all
	@set -e; for test in $(BINARIES); do timeout 60s ./$$test; done
	@python3 -I -B $(SRC)/check_trace.py $(OUT)/test_profile

-include $(addsuffix .d,$(BINARIES))
