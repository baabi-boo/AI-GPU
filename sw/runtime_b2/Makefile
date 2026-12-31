# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/sw/runtime_b2
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(OUT)/libaigpu_b2.a
SOURCES := command.cpp memory.cpp scheduler.cpp graph.cpp graph_plan.cpp capture.cpp \
           tensor.cpp tensor_copy.cpp tensor_index.cpp \
           vmm_space.cpp vmm_mapping.cpp vmm_access.cpp \
           managed.cpp managed_cache.cpp profile.cpp graph_profile.cpp
OBJECTS := $(patsubst %.cpp,$(OUT)/%.o,$(SOURCES))
PARTITIONS := resources.cpp placement.cpp fabric.cpp incident.cpp peer.cpp
OBJECTS += $(patsubst %.cpp,$(OUT)/partition/%.o,$(PARTITIONS))
CODEC := checksum.cpp lz.cpp deflate.cpp frames.cpp port.cpp decoder.cpp
OBJECTS += $(patsubst %.cpp,$(OUT)/codec/%.o,$(CODEC))
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -fPIC -I$(SRC)/include
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CXXFLAGS += -O2
endif

.PHONY: all
all: $(LIB)

$(OUT)/%.o: $(SRC)/src/%.cpp Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -c $< -o $@

$(OUT)/partition/%.o: $(SRC)/partition/%.cpp Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -c $< -o $@

$(OUT)/codec/%.o: $(SRC)/codec/%.cpp Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -c $< -o $@

$(LIB): $(OBJECTS) Makefile
	@set -e; archive=$@.$$$$; trap 'rm -f "$$archive"' EXIT; \
	  $(AR) rcs "$$archive" $(OBJECTS); mv "$$archive" $@

-include $(OBJECTS:.o=.d)
