# SPDX-License-Identifier: Apache-2.0
# Invoke with -f from a fresh out-of-tree job directory, setting ROOT_DIR
# and SIM_BUILD on the command line. Both trees must already be configured.
ifeq ($(origin ROOT_DIR),undefined)
$(error ROOT_DIR is the configured application build tree)
endif
ifeq ($(origin SIM_BUILD),undefined)
$(error SIM_BUILD is the read-only matching runtime tree)
endif
include $(ROOT_DIR)/config.mk

PROJECT := aigpu_cc
NATIVE_DIR := $(VORTEX_HOME)/compiler/aigpu_cc/rv64/native
VORTEX_KN_PATH := $(SIM_BUILD)/sw/kernel
VORTEX_RT_LIB := $(SIM_BUILD)/sw/runtime
KERNEL_LIB := vortex2
SRCS := $(NATIVE_DIR)/runner.cpp
HDRS := $(NATIVE_DIR)/abi.hpp $(NATIVE_DIR)/dxa.hpp
VX_SRCS := device.cpp
VX_HDRS := $(NATIVE_DIR)/abi.hpp $(NATIVE_DIR)/device.hpp $(NATIVE_DIR)/numeric.hpp
VX_HDRS += $(NATIVE_DIR)/lowp.hpp $(NATIVE_DIR)/mx.hpp
VX_CFLAGS := -I$(NATIVE_DIR)
include $(ROOT_DIR)/tests/regression/common.mk

ifeq ($(wildcard $(VORTEX_KN_PATH)/libvortex2.a),)
$(error required prebuilt libvortex2.a is missing)
endif
ifeq ($(wildcard $(VORTEX_RT_LIB)/libvortex.so),)
$(error required prebuilt libvortex.so is missing)
endif

# Never invoke the runtime sub-make. Only compile the host adapter here.
runner: $(SRCS) $(HDRS) $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $(SRCS) $(LDFLAGS) -o $@
