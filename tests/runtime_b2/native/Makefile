# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

PROJECT := runtime_native
SRC := $(VORTEX_HOME)/tests/runtime_b2/native
B2_SRC := $(VORTEX_HOME)/sw/runtime_b2
B2 := $(ROOT_DIR)/sw/runtime_b2
LIB_ROOT := $(VORTEX_HOME)/sw/libs
BLAS := $(LIB_ROOT)/aigpu_blas
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
BASE := $(B2)/$(OUT)/libaigpu_b2.a
NATIVE := $(B2)/native/$(OUT)/libaigpu_native.a
SRCS := $(SRC)/test_native.cpp $(SRC)/test_image.cpp $(SRC)/test_dispatch.cpp \
        $(SRC)/test_bridge.cpp $(SRC)/test_wmma.cpp \
        $(SRC)/test_pool.cpp $(SRC)/test_pipeline.cpp \
        $(BLAS)/pack_wmma.cpp $(BLAS)/plan.cpp $(BLAS)/resident_io.cpp \
        $(BLAS)/resident.cpp $(BLAS)/projection.cpp
HDRS := $(SRC)/cases.hpp $(SRC)/args.hpp $(SRC)/../check.hpp \
        $(wildcard $(B2_SRC)/include/aigpu/*.hpp) \
        $(wildcard $(LIB_ROOT)/aigpu_quant/*.hpp) $(wildcard $(BLAS)/*.hpp) \
        $(NATIVE) $(BASE)
VX_SRCS := $(SRC)/fixture_kernel.cpp $(BLAS)/wmma_device.cpp \
           $(BLAS)/repack_device.cpp $(LIB_ROOT)/aigpu_quant/device.cpp
VX_HDRS := $(SRC)/args.hpp $(BLAS)/wmma.hpp $(BLAS)/group.hpp $(BLAS)/work.hpp \
           $(BLAS)/pack_layout.hpp $(BLAS)/panel.hpp $(BLAS)/repack.hpp \
           $(wildcard $(LIB_ROOT)/aigpu_quant/*.hpp)
VX_CFLAGS += -std=c++17 -I$(LIB_ROOT)
CXXFLAGS += -I$(B2_SRC)/include -I$(LIB_ROOT) -pthread
LDFLAGS += $(NATIVE) $(BASE)
KERNEL_LIB := vortex2

include ../../regression/common.mk

ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g1 -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
endif

.PHONY: libraries check-native
libraries:
	$(MAKE) -C $(B2)/native

$(NATIVE) $(BASE): libraries
	@test -f $@

# Pair with a prebuilt matching tile. Unlike run-simx this target reads the
# dispatcher and simulator in place, allowing a separate read-only runtime.
$(OUT)/$(PROJECT): $(SRCS) $(HDRS) $(CONFIG_STAMP) Makefile
	@mkdir -p $(dir $@)
	@test -f $(RT_LIB_DIR)/libvortex.so
	$(CXX) $(CXXFLAGS) $(SRCS) $(LDFLAGS) -o $@

check-native: $(OUT)/$(PROJECT) kernel.vxbin
	@test "$(XLEN)" = 64 && test "$(PROFILE)" = "aigpu-b2-tile"
	@test -f $(RT_LIB_DIR)/libvortex-simx.so
	env -u VORTEX_DRIVER LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./$(OUT)/$(PROJECT) --unset
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  timeout 120s ./$(OUT)/$(PROJECT)
