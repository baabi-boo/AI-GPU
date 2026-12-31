# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

PROJECT := moe_device
LIB_ROOT := $(VORTEX_HOME)/sw/libs
TEST_ROOT := $(VORTEX_HOME)/tests/libs
SRC_DIR := $(TEST_ROOT)/aigpu_moe
BLAS := $(LIB_ROOT)/aigpu_blas
DNN := $(LIB_ROOT)/aigpu_dnn
MOE := $(LIB_ROOT)/aigpu_moe
COMMON := $(BLAS)/arena.cpp $(BLAS)/engine.cpp $(BLAS)/resident_io.cpp
SRCS := $(SRC_DIR)/test_device.cpp $(COMMON)
VX_SRCS := $(MOE)/routing_device.cpp
VX_HDRS := $(wildcard $(LIB_ROOT)/aigpu_quant/*.hpp $(MOE)/*.hpp) \
           $(DNN)/activation.hpp $(DNN)/epilogue.hpp $(DNN)/rows.hpp $(DNN)/summary.hpp
HDRS := $(VX_HDRS) $(TEST_ROOT)/tensor_fixture.hpp $(TEST_ROOT)/check.hpp $(TEST_ROOT)/vx_fixture.hpp \
        $(TEST_ROOT)/tensor_vx.hpp $(wildcard $(BLAS)/*.hpp $(SRC_DIR)/*.hpp)
VX_CFLAGS += -std=c++17 -I$(LIB_ROOT)
CXXFLAGS += -I$(LIB_ROOT) -I$(TEST_ROOT)
KERNEL_LIB := vortex2

include ../../regression/common.mk

HOST_TEST_FLAGS := -std=c++17 -Wall -Wextra -Werror -pedantic -O1 -g1 \
                   -fsanitize=undefined -fno-sanitize-recover=all -I$(LIB_ROOT) -I$(TEST_ROOT)

.PHONY: moe-host
moe-host: test_routing test_transfer test_gradient test_layout
	./test_routing
	./test_transfer
	./test_gradient
	./test_layout

test_%: $(SRC_DIR)/test_%.cpp $(HDRS)
	$(CXX) $(HOST_TEST_FLAGS) $< -o $@
