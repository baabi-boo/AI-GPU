# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

PROJECT := drm_native
SRC := $(VORTEX_HOME)/tests/runtime_b2/drm_native
RUNTIME := $(ROOT_DIR)/sw/runtime_b2
DRIVER := $(ROOT_DIR)/sw/driver/aigpu_drm
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIBS := $(RUNTIME)/drm/$(OUT)/libaigpu_b2_drm_native.a \
        $(RUNTIME)/drm/$(OUT)/libaigpu_b2_drm.a \
        $(RUNTIME)/native/$(OUT)/libaigpu_native.a $(RUNTIME)/$(OUT)/libaigpu_b2.a \
        $(DRIVER)/$(OUT)/libaigpu_drm_mock.a
SRCS := $(SRC)/test_native.cpp
HDRS := $(SRC)/migration.hpp $(SRC)/paged.hpp $(SRC)/../native/args.hpp $(SRC)/../check.hpp $(SRC)/../drm/fixture.hpp \
        $(wildcard $(VORTEX_HOME)/sw/runtime_b2/include/aigpu/*.hpp) $(LIBS)
VX_SRCS := $(SRC)/../native/fixture_kernel.cpp
VX_HDRS := $(SRC)/../native/args.hpp
VX_CFLAGS += -std=c++17
CXXFLAGS += -pthread -I$(VORTEX_HOME)/sw/runtime_b2/include -I$(VORTEX_HOME)/sw/driver/aigpu_drm/include
LDFLAGS += $(LIBS)
KERNEL_LIB := vortex2

include ../../regression/common.mk

ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g1 -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
endif

.PHONY: libraries check-native
libraries:
	$(MAKE) -C $(RUNTIME)/drm native

$(LIBS): libraries
	@test -f $@

$(OUT)/$(PROJECT): $(SRCS) $(HDRS) $(CONFIG_STAMP) Makefile
	@mkdir -p $(dir $@)
	@test -f $(RT_LIB_DIR)/libvortex.so
	$(CXX) $(CXXFLAGS) $(SRCS) $(LDFLAGS) -o $@

# Reuse a prebuilt RV64 dispatcher and matching runtime, read-only.
check-native: $(OUT)/$(PROJECT) kernel.vxbin
	@test "$(XLEN)" = 64 && test "$(PROFILE)" = "aigpu-b2-tile"
	@test -f $(RT_LIB_DIR)/libvortex-simx.so
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
	  timeout 120s ./$(OUT)/$(PROJECT)
