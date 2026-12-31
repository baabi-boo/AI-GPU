# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/sw/runtime_b2
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(OUT)/libaigpu_b2_ccl.a
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -fPIC \
            -I$(SRC)/include -I$(VORTEX_HOME)/sw/ccl/include
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CXXFLAGS += -O2
endif

.PHONY: all
all: $(LIB)

$(OUT)/%.o: $(SRC)/ccl/%.cpp Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -c $< -o $@

$(LIB): $(OUT)/collective.o $(OUT)/distributed.o
	@set -e; archive=$@.$$$$; trap 'rm -f "$$archive"' EXIT; \
	  $(AR) rcs "$$archive" $^; mv "$$archive" $@

-include $(OUT)/collective.d $(OUT)/distributed.d
