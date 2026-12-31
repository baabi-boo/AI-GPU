# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/sw/runtime_b2
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
BASE := ../$(OUT)/libaigpu_b2.a
LIB := $(OUT)/libaigpu.so
MAP := $(SRC)/capi/aigpu.map
SOURCES := registry.cpp context.cpp stream.cpp command.cpp profile.cpp \
           graph.cpp capture.cpp graph_profile.cpp \
           space.cpp vm_command.cpp managed.cpp \
           tensor.cpp tensor_command.cpp codec.cpp \
           partition.cpp inventory.cpp peer.cpp
OBJECTS := $(patsubst %.cpp,$(OUT)/%.o,$(SOURCES))
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -fPIC -I$(SRC)/include
LDFLAGS += -pthread -shared -Wl,--version-script=$(MAP),-z,defs,-soname,libaigpu.so
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
LDFLAGS += -fsanitize=$(SANITIZE)
else
CXXFLAGS += -O2
endif

NATIVE ?= 0
BASE_DIR := ..
ifeq ($(NATIVE),1)
VORTEX_RT_LIB ?= $(ROOT_DIR)/sw/runtime
BASE_DIR := ../native
BASE := $(BASE_DIR)/$(OUT)/libaigpu_native.a $(BASE)
LIB := $(OUT)/native/libaigpu.so
EXTENSION := device.cpp transfer.cpp event.cpp bridge.cpp image.cpp dispatch.cpp \
             client.cpp pool.cpp pipeline.cpp
OBJECTS += $(patsubst %.cpp,$(OUT)/native/%.o,$(EXTENSION))
LIBS += -L$(VORTEX_RT_LIB) -lvortex
else ifneq ($(NATIVE),0)
$(error NATIVE must be 0 or 1)
endif

.PHONY: all base
all: $(LIB)

base:
	$(MAKE) -C $(BASE_DIR)

$(BASE): base
	@test -f $@

$(OUT)/%.o: $(SRC)/capi/%.cpp Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -c $< -o $@

$(OUT)/native/%.o: $(SRC)/capi_native/%.cpp Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -I$(VORTEX_HOME)/sw/runtime/include -MMD -MP -c $< -o $@

$(LIB): $(BASE) $(OBJECTS) $(MAP) Makefile
	@set -e; output=$@.$$$$; trap 'rm -f "$$output"' EXIT; \
	  $(CXX) $(LDFLAGS) $(OBJECTS) $(BASE) $(LIBS) -o "$$output"; mv "$$output" $@

-include $(OBJECTS:.o=.d)
