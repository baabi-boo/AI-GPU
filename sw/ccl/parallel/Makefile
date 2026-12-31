# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/sw/ccl
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(OUT)/libaigpu_mlp.a
SOURCES := model.cpp fields.cpp shard.cpp reduction.cpp protocol.cpp host.cpp \
           dispatch.cpp resident.cpp results.cpp
OBJECTS := $(addprefix $(OUT)/,$(SOURCES:.cpp=.o))
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -fPIC -ffp-contract=off \
            -I$(SRC)/include -I$(VORTEX_HOME)/sw/libs \
            -I$(VORTEX_HOME)/sw/runtime_b2/include -I$(VORTEX_HOME)/sw/runtime/include
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g1 -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CXXFLAGS += -O2
endif

.PHONY: all
all: $(LIB)

$(OUT)/%.o: $(SRC)/parallel/%.cpp Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -c $< -o $@

$(LIB): $(OBJECTS) Makefile
	@set -e; archive=$@.$$$$; trap 'rm -f "$$archive"' EXIT; \
	  $(AR) rcs "$$archive" $(OBJECTS); mv "$$archive" $@

-include $(OBJECTS:.o=.d)
