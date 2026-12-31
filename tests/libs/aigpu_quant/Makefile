# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

PROJECT := quant_device
LIB_ROOT := $(VORTEX_HOME)/sw/libs
TEST_ROOT := $(VORTEX_HOME)/tests/libs
SRCS := $(TEST_ROOT)/aigpu_quant/test_device.cpp
VX_SRCS := $(LIB_ROOT)/aigpu_quant/device.cpp
VX_HDRS := $(wildcard $(LIB_ROOT)/aigpu_quant/*.hpp)
HDRS := $(VX_HDRS) $(TEST_ROOT)/check.hpp $(TEST_ROOT)/vx_fixture.hpp
VX_CFLAGS += -std=c++17 -I$(LIB_ROOT)
CXXFLAGS += -I$(LIB_ROOT) -I$(TEST_ROOT)
KERNEL_LIB := vortex2

include ../../regression/common.mk
