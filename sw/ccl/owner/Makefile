# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/sw/ccl
B2 := $(ROOT_DIR)/sw/runtime_b2
VORTEX_RT_LIB ?= $(ROOT_DIR)/sw/runtime
BASE := obj/$(if $(SANITIZE),$(SANITIZE),release)
OUT := $(BASE)$(if $(filter 1,$(NATIVE)),-simx)
LIB := $(OUT)/libaigpu_ccl_owner.so
SOURCES := api.cpp budget.cpp context.cpp input.cpp output.cpp
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -ffp-contract=off \
            -fPIC -I$(SRC)/include -I$(VORTEX_HOME)/sw/libs
LDFLAGS += -pthread -shared -Wl,-z,defs,--version-script=$(SRC)/owner/exports.map
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g1 -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
LDFLAGS += -fsanitize=$(SANITIZE)
else
CXXFLAGS += -O2
endif

ifeq ($(NATIVE),1)
SOURCES += native.cpp
CXXFLAGS += -DAIGPU_CCL_OWNER_NATIVE -I$(VORTEX_HOME)/sw/runtime_b2/include \
            -I$(VORTEX_HOME)/sw/runtime/include
LIBRARIES := $(B2)/native/$(BASE)/libaigpu_native.a $(B2)/$(BASE)/libaigpu_b2.a
LDFLAGS += -L$(VORTEX_RT_LIB) -lvortex -lz
endif

OBJECTS := $(patsubst %.cpp,$(OUT)/%.o,$(SOURCES))

.PHONY: all dependencies
all: $(LIB)

ifeq ($(NATIVE),1)
dependencies:
	$(MAKE) -C $(B2)/native

$(LIBRARIES): dependencies
	@test -f $@
endif

$(OUT)/%.o: $(SRC)/owner/%.cpp Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -c $< -o $@

$(LIB): $(OBJECTS) $(LIBRARIES) $(SRC)/owner/exports.map Makefile
	$(CXX) $(OBJECTS) $(LIBRARIES) $(LDFLAGS) -o $@

-include $(OBJECTS:.o=.d)
