# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/sw/runtime_b2
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(OUT)/libaigpu_native.a
SOURCES := device.cpp buffer.cpp image.cpp module.cpp geometry.cpp launch.cpp \
           event.cpp queue.cpp transfer.cpp submit.cpp bridge.cpp \
           pool.cpp heap.cpp workspace.cpp pipeline.cpp
OBJECTS := $(patsubst %.cpp,$(OUT)/%.o,$(SOURCES))
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -fPIC \
            -I$(SRC)/include -I$(VORTEX_HOME)/sw/runtime/include
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CXXFLAGS += -O2
endif

.PHONY: all base
all: base $(LIB)

base:
	$(MAKE) -C ..

$(OUT)/%.o: $(SRC)/native/%.cpp Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -c $< -o $@

$(LIB): $(OBJECTS) Makefile
	@set -e; archive=$@.$$$$; trap 'rm -f "$$archive"' EXIT; \
	  $(AR) rcs "$$archive" $(OBJECTS); mv "$$archive" $@

-include $(OBJECTS:.o=.d)
