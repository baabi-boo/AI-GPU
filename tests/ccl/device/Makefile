# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

PROJECT := resident
SRC := $(VORTEX_HOME)/tests/ccl/device
CCL := $(ROOT_DIR)/sw/ccl
CCL_SRC := $(VORTEX_HOME)/sw/ccl
B2 := $(ROOT_DIR)/sw/runtime_b2
B2_SRC := $(VORTEX_HOME)/sw/runtime_b2
LIBS_SRC := $(VORTEX_HOME)/sw/libs
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
CORE := $(CCL)/$(OUT)/libaigpu_ccl.a
TRANSPORT := $(CCL)/transport/$(OUT)/libaigpu_ccl_transport.a
RESIDENT := $(CCL)/device/$(OUT)/libaigpu_ccl_resident.a
NATIVE := $(B2)/native/$(OUT)/libaigpu_native.a
RUNTIME := $(B2)/$(OUT)/libaigpu_b2.a
LIBRARIES := $(RESIDENT) $(TRANSPORT) $(CORE) $(NATIVE) $(RUNTIME)
SRCS := $(SRC)/test_native.cpp $(SRC)/workload.cpp
HEADERS := $(wildcard $(CCL_SRC)/include/aigpu/ccl/*.hpp) \
           $(wildcard $(B2_SRC)/include/aigpu/*.hpp) $(SRC)/../check.hpp
HDRS := $(HEADERS) $(SRC)/workload.hpp $(LIBRARIES)
VX_SRCS := $(CCL_SRC)/device/collective_kernel.cpp
VX_HDRS := $(wildcard $(LIBS_SRC)/aigpu_quant/*.hpp) \
           $(CCL_SRC)/include/aigpu/ccl/scalars.hpp \
           $(wildcard $(CCL_SRC)/include/aigpu/ccl/detail/*.hpp) \
           $(addprefix $(CCL_SRC)/device/,dispatch.hpp address.hpp compute.hpp)
VX_CFLAGS += -std=c++17 -ffp-contract=off -I$(CCL_SRC)/include -I$(LIBS_SRC)
CXXFLAGS += -I$(CCL_SRC)/include -I$(LIBS_SRC) -I$(B2_SRC)/include -pthread
LDFLAGS += $(LIBRARIES) -lz
KERNEL_LIB := vortex2

include ../../regression/common.mk

ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g1 -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
endif

.PHONY: libraries check-host check-native
libraries:
	$(MAKE) -C $(CCL)
	$(MAKE) -C $(CCL)/transport
	$(MAKE) -C $(B2)/native
	$(MAKE) -C $(CCL)/device

$(LIBRARIES): libraries
	@test -f $@

$(OUT)/test_host: $(SRC)/test_host.cpp $(HEADERS) $(VX_HDRS) $(RESIDENT) $(TRANSPORT) $(CORE) Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) $< $(RESIDENT) $(TRANSPORT) $(CORE) -lz -o $@

check-host: $(OUT)/test_host
	timeout 180s ./$<

$(OUT)/$(PROJECT): $(SRCS) $(HDRS) $(CONFIG_STAMP) Makefile
	@mkdir -p $(dir $@)
	@test -f $(RT_LIB_DIR)/libvortex.so
	$(CXX) $(CXXFLAGS) $(SRCS) $(LDFLAGS) -o $@

check-native: $(OUT)/$(PROJECT) kernel.vxbin
	@test "$(XLEN)" = 64 && test "$(PROFILE)" = "aigpu-b2-tile"
	@test -f $(RT_LIB_DIR)/libvortex-simx.so
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  timeout 600s ./$(OUT)/$(PROJECT)
