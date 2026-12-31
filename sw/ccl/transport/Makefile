# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/sw/ccl
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(OUT)/libaigpu_ccl_transport.a
SOURCES := descriptor.cpp session.cpp io.cpp frame.cpp manifest.cpp transaction.cpp \
           metadata.cpp split.cpp rights.cpp exchange.cpp bootstrap.cpp process.cpp
OBJECTS := $(addprefix $(OUT)/,$(SOURCES:.cpp=.o))
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -fPIC -I$(SRC)/include
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CXXFLAGS += -O2
endif

.PHONY: all
all: $(LIB)

$(OUT)/%.o: $(SRC)/transport/%.cpp Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -c $< -o $@

$(LIB): $(OBJECTS) Makefile
	@set -e; archive=$@.$$$$; trap 'rm -f "$$archive"' EXIT; \
	  $(AR) rcs "$$archive" $(OBJECTS); mv "$$archive" $@

-include $(OBJECTS:.o=.d)
