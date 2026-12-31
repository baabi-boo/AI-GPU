# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/runtime_b2/partition
RUNTIME := $(ROOT_DIR)/sw/runtime_b2
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(RUNTIME)/$(OUT)/libaigpu_b2.a
CHECKS := $(addprefix $(OUT)/test_,placement peer incident)
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -I$(VORTEX_HOME)/sw/runtime_b2/include
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CXXFLAGS += -O2
endif

.PHONY: all check runtime
all: $(CHECKS)

runtime:
	$(MAKE) -C $(RUNTIME)

$(LIB): runtime
	@test -f $@

$(OUT)/test_%: $(SRC)/test_%.cpp $(LIB) Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -MF $@.d $< $(LIB) -o $@

check: all
	@set -e; for item in $(CHECKS); do timeout 120s ./$$item; done

-include $(addsuffix .d,$(CHECKS))
