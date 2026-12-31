# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

PROJECT := sharded_mlp
SRC := $(VORTEX_HOME)/tests/ccl/parallel
CCL := $(ROOT_DIR)/sw/ccl
CCL_SRC := $(VORTEX_HOME)/sw/ccl
B2 := $(ROOT_DIR)/sw/runtime_b2
B2_SRC := $(VORTEX_HOME)/sw/runtime_b2
LIBS_SRC := $(VORTEX_HOME)/sw/libs
DNN := $(LIBS_SRC)/aigpu_dnn
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
CORE := $(CCL)/$(OUT)/libaigpu_ccl.a
TRANSPORT := $(CCL)/transport/$(OUT)/libaigpu_ccl_transport.a
RESIDENT := $(CCL)/device/$(OUT)/libaigpu_ccl_resident.a
MLP := $(CCL)/parallel/$(OUT)/libaigpu_mlp.a
NATIVE := $(B2)/native/$(OUT)/libaigpu_native.a
RUNTIME := $(B2)/$(OUT)/libaigpu_b2.a
HOST_LIBS := $(MLP) $(TRANSPORT) $(CORE)
NATIVE_LIBS := $(RESIDENT) $(NATIVE) $(RUNTIME)
LIBRARIES := $(MLP) $(RESIDENT) $(TRANSPORT) $(CORE) $(NATIVE) $(RUNTIME)
TESTS := $(addprefix $(OUT)/test_,model numeric protocol)
SRCS := $(SRC)/test_native.cpp
HEADERS := $(wildcard $(CCL_SRC)/include/aigpu/ccl/*.hpp) \
           $(wildcard $(B2_SRC)/include/aigpu/*.hpp) $(SRC)/../check.hpp $(SRC)/fixture.hpp
VX_SRCS := $(CCL_SRC)/device/collective_kernel.cpp $(DNN)/ffn/ffn_device.cpp
VX_HDRS := $(wildcard $(LIBS_SRC)/aigpu_quant/*.hpp $(DNN)/*.hpp $(DNN)/batch/*.hpp $(DNN)/ffn/*.hpp) \
           $(LIBS_SRC)/aigpu_flash/native.h $(DNN)/ffn/native.h \
           $(CCL_SRC)/include/aigpu/ccl/scalars.hpp \
           $(wildcard $(CCL_SRC)/include/aigpu/ccl/detail/*.hpp) \
           $(addprefix $(CCL_SRC)/device/,dispatch.hpp address.hpp compute.hpp)
HDRS := $(HEADERS) $(LIBRARIES) $(VX_HDRS)
VX_CFLAGS += -std=c++17 -ffp-contract=off -I$(CCL_SRC)/include -I$(LIBS_SRC)
CXXFLAGS += -I$(CCL_SRC)/include -I$(LIBS_SRC) -I$(B2_SRC)/include -pthread -ffp-contract=off
LDFLAGS += $(LIBRARIES) -lz
KERNEL_LIB := vortex2

include ../../regression/common.mk

ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g1 -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
endif

.PHONY: dependencies libraries native-libs check-host check-native
dependencies:
	$(MAKE) -C $(CCL)
	$(MAKE) -C $(CCL)/transport

libraries: dependencies
	$(MAKE) -C $(CCL)/parallel

native-libs:
	$(MAKE) -C $(B2)/native
	$(MAKE) -C $(CCL)/device

$(HOST_LIBS): libraries
	@test -f $@

$(NATIVE_LIBS): native-libs
	@test -f $@

$(OUT)/test_%: $(SRC)/test_%.cpp $(HEADERS) $(VX_HDRS) $(HOST_LIBS) Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) $< $(HOST_LIBS) -lz -o $@

check-host: $(TESTS)
	@set -e; for test in $(TESTS); do timeout 240s ./$$test; done

vx_start.o kernel.elf: Makefile

$(OUT)/$(PROJECT): $(SRCS) $(HDRS) $(CONFIG_STAMP) Makefile
	@mkdir -p $(dir $@)
	@test -f $(RT_LIB_DIR)/libvortex.so
	$(CXX) $(CXXFLAGS) $(SRCS) $(LDFLAGS) -o $@

check-native: $(OUT)/$(PROJECT) kernel.vxbin
	@test "$(XLEN)" = 64 && test "$(PROFILE)" = "aigpu-b2-tile"
	@test -f $(RT_LIB_DIR)/libvortex-simx.so
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  timeout 720s ./$(OUT)/$(PROJECT)
