# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/sw/ccl
BUILD := obj/$(if $(SANITIZE),$(SANITIZE),release)
OUT := $(BUILD)
BASE := ../$(BUILD)/libaigpu_ccl.a
SONAME := libaigpu_ccl.so
MAP := $(SRC)/capi/aigpu_ccl.map
SOURCES := registry.cpp topology.cpp plan.cpp execute.cpp
ifeq ($(DISTRIBUTED),1)
OUT := $(BUILD)-dist
SONAME := libaigpu_ccl_dist.so
TRANSPORT := ../transport/$(BUILD)/libaigpu_ccl_transport.a
SOURCES += connection.cpp directory.cpp exchange.cpp launcher.cpp
CXXFLAGS += -DAIGPU_CCL_DISTRIBUTED=1
LDLIBS += -lz
endif
LIB := $(OUT)/$(SONAME)
OBJECTS := $(patsubst %.cpp,$(OUT)/%.o,$(SOURCES))
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -fPIC -I$(SRC)/include
LDFLAGS += -pthread -shared -Wl,--version-script=$(MAP),-z,defs,-soname,$(SONAME)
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

ifeq ($(DISTRIBUTED),1)
.PHONY: transport
transport:
	$(MAKE) -C ../transport

$(TRANSPORT): transport
	@test -f $@
endif

$(BASE): base
	@test -f $@

$(OUT)/%.o: $(SRC)/capi/%.cpp Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -c $< -o $@

$(LIB): $(BASE) $(TRANSPORT) $(OBJECTS) $(MAP) Makefile
	@set -e; output=$@.$$$$; trap 'rm -f "$$output"' EXIT; \
	  $(CXX) $(LDFLAGS) $(OBJECTS) $(TRANSPORT) $(BASE) $(LDLIBS) -o "$$output"; mv "$$output" $@

-include $(OBJECTS:.o=.d)
