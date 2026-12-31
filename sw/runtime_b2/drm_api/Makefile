# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/sw/runtime_b2
DRM := $(VORTEX_HOME)/sw/driver/aigpu_drm
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(OUT)/libaigpu_drm.so
BASE := ../drm/$(OUT)/libaigpu_b2_drm.a ../$(OUT)/libaigpu_b2.a \
        ../../driver/aigpu_drm/$(OUT)/libaigpu_drm_mock.a
MAP := $(SRC)/capi/aigpu.map
CAPI := $(patsubst $(SRC)/capi/%.cpp,../capi/$(OUT)/%.o,$(wildcard $(SRC)/capi/*.cpp))
SOURCES := board.cpp lease.cpp region.cpp policy.cpp survey.cpp program.cpp move.cpp bridge.cpp \
           image.cpp archive.cpp journal.cpp
OBJECTS := $(patsubst %.cpp,$(OUT)/%.o,$(SOURCES))
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -fPIC \
            -I$(SRC)/include -I$(DRM)/include
LDFLAGS += -pthread -shared -Wl,--version-script=$(MAP),-z,defs,-soname,libaigpu_drm.so
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
LDFLAGS += -fsanitize=$(SANITIZE)
else
CXXFLAGS += -O2
endif

.PHONY: all runtime
all: $(LIB)

# One DSO, one host registry and error channel. Build each dependency
# under its own Makefile, sequencing the two users of the base archive.
runtime:
	$(MAKE) -C ../capi NATIVE=0
	$(MAKE) -C ../drm

$(BASE) $(CAPI): runtime
	@test -f $@

$(OUT)/%.o: $(SRC)/drm_api/%.cpp Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -c $< -o $@

$(LIB): $(BASE) $(CAPI) $(OBJECTS) $(MAP) Makefile
	@set -e; output=$@.$$$$; trap 'rm -f "$$output"' EXIT; \
	  $(CXX) $(LDFLAGS) $(CAPI) $(OBJECTS) $(BASE) -o "$$output"; mv "$$output" $@

-include $(OBJECTS:.o=.d)
