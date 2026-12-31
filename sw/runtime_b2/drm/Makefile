# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/sw/runtime_b2
DRM := $(VORTEX_HOME)/sw/driver/aigpu_drm
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(OUT)/libaigpu_b2_drm.a
STAGE := $(OUT)/libaigpu_b2_drm_native.a
SOURCES := status.cpp device.cpp monitor.cpp lease.cpp fault.cpp region.cpp \
           io.cpp pages.cpp encoder.cpp program.cpp execute.cpp bridge.cpp
SOURCES += cache.cpp service.cpp survey.cpp cache_fill.cpp page_move.cpp page_batch.cpp
SOURCES += checkpoint/image.cpp checkpoint/capture.cpp checkpoint/inspect.cpp checkpoint/archive.cpp \
           checkpoint/format.cpp checkpoint/delta.cpp checkpoint/incremental.cpp checkpoint/restore.cpp
SOURCES += checkpoint/journal.cpp checkpoint/record.cpp
OBJECTS := $(patsubst %.cpp,$(OUT)/%.o,$(SOURCES))
NATIVE := $(OUT)/native_plan.o $(OUT)/native_graph.o
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -fPIC \
            -I$(SRC)/include -I$(DRM)/include
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CXXFLAGS += -O2
endif

.PHONY: all base driver native
all: base driver $(LIB)

base:
	$(MAKE) -C ..

driver:
	$(MAKE) -C ../../driver/aigpu_drm

native: all $(STAGE)
	$(MAKE) -C ../native

$(NATIVE): CXXFLAGS += -I$(VORTEX_HOME)/sw/runtime/include

$(OUT)/%.o: $(SRC)/drm/%.cpp Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -c $< -o $@

$(LIB): $(OBJECTS) Makefile
	@set -e; archive=$@.$$$$; trap 'rm -f "$$archive"' EXIT; \
	  $(AR) rcs "$$archive" $(OBJECTS); mv "$$archive" $@

$(STAGE): $(NATIVE) Makefile
	@set -e; archive=$@.$$$$; trap 'rm -f "$$archive"' EXIT; \
	  $(AR) rcs "$$archive" $(NATIVE); mv "$$archive" $@

-include $(OBJECTS:.o=.d) $(NATIVE:.o=.d)
