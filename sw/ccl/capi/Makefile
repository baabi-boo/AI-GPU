# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/sw/ccl
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
BASE := ../$(OUT)/libaigpu_ccl.a
LIB := $(OUT)/libaigpu_ccl.so
MAP := $(SRC)/capi/aigpu_ccl.map
SOURCES := registry.cpp topology.cpp plan.cpp execute.cpp
OBJECTS := $(patsubst %.cpp,$(OUT)/%.o,$(SOURCES))
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -fPIC -I$(SRC)/include
LDFLAGS += -pthread -shared -Wl,--version-script=$(MAP),-z,defs,-soname,libaigpu_ccl.so
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
LDFLAGS += -fsanitize=$(SANITIZE)
else
CXXFLAGS += -O2
endif

.PHONY: all base
all: $(LIB)

base:
	$(MAKE) -C ..

$(BASE): base
	@test -f $@

$(OUT)/%.o: $(SRC)/capi/%.cpp Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -c $< -o $@

$(LIB): $(BASE) $(OBJECTS) $(MAP) Makefile
	@set -e; output=$@.$$$$; trap 'rm -f "$$output"' EXIT; \
	  $(CXX) $(LDFLAGS) $(OBJECTS) $(BASE) -o "$$output"; mv "$$output" $@

-include $(OBJECTS:.o=.d)
