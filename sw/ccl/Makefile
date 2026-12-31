# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/sw/ccl
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(OUT)/libaigpu_ccl.a
SOURCES := types.cpp layout.cpp number.cpp topology.cpp routes.cpp \
           partition.cpp ring.cpp tree.cpp measure.cpp audit.cpp plan.cpp \
           participant.cpp execute.cpp tensor.cpp
OBJECTS := $(addprefix $(OUT)/,$(SOURCES:.cpp=.o))
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -fPIC \
            -I$(SRC)/include -I$(VORTEX_HOME)/sw/libs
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

$(LIB): $(OBJECTS) Makefile
	@set -e; archive=$@.$$$$; trap 'rm -f "$$archive"' EXIT; \
	  $(AR) rcs "$$archive" $(OBJECTS); mv "$$archive" $@

-include $(OBJECTS:.o=.d)
