# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/ccl/transport
CCL := $(ROOT_DIR)/sw/ccl
RT := $(ROOT_DIR)/sw/runtime_b2
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(CCL)/$(OUT)/libaigpu_ccl.a
SOCKETS := $(CCL)/transport/$(OUT)/libaigpu_ccl_transport.a
HOST := $(RT)/$(OUT)/libaigpu_b2.a
ADAPTER := $(RT)/ccl/$(OUT)/libaigpu_b2_ccl.a
TESTS := exchange failures workers runtime split
BINS := $(addprefix $(OUT)/test_,$(TESTS))
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror \
            -I$(VORTEX_HOME)/sw/ccl/include -I$(VORTEX_HOME)/sw/runtime_b2/include
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CXXFLAGS += -O2
endif

.PHONY: all libraries check
all: $(BINS)

libraries:
	$(MAKE) -C $(CCL)
	$(MAKE) -C $(CCL)/transport
	$(MAKE) -C $(RT)
	$(MAKE) -C $(RT)/ccl

$(LIB) $(HOST) $(ADAPTER) $(SOCKETS): libraries
	@test -f $@

$(OUT)/test_%: $(SRC)/test_%.cpp $(SRC)/../check.hpp $(ADAPTER) $(SOCKETS) $(LIB) $(HOST) Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP $< $(ADAPTER) $(SOCKETS) $(LIB) $(HOST) -lz -o $@

check: all
	@set -e; for test in $(BINS); do timeout 150s ./$$test; done

-include $(addsuffix .d,$(BINS))
