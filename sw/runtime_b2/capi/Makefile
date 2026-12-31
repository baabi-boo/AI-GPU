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
           tensor.cpp tensor_command.cpp
OBJECTS := $(patsubst %.cpp,$(OUT)/%.o,$(SOURCES))
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -fPIC -I$(SRC)/include
LDFLAGS += -pthread -shared -Wl,--version-script=$(MAP),-z,defs,-soname,libaigpu.so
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
