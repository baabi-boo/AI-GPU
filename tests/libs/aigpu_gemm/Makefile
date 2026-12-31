# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

PROJECT := gemm_device
LIB_ROOT := $(VORTEX_HOME)/sw/libs
TEST_ROOT := $(VORTEX_HOME)/tests/libs
BLAS := $(LIB_ROOT)/aigpu_blas
SRC_DIR := $(TEST_ROOT)/aigpu_gemm
SRCS := $(SRC_DIR)/test_device.cpp $(SRC_DIR)/test_resident.cpp \
        $(BLAS)/pack_wmma.cpp $(BLAS)/plan.cpp $(BLAS)/resident_io.cpp \
        $(BLAS)/resident.cpp $(BLAS)/projection.cpp
VX_SRCS := $(BLAS)/wmma_device.cpp $(BLAS)/repack_device.cpp $(LIB_ROOT)/aigpu_quant/device.cpp
VX_HDRS := $(wildcard $(LIB_ROOT)/aigpu_quant/*.hpp) $(BLAS)/wmma.hpp $(BLAS)/group.hpp $(BLAS)/work.hpp
VX_HDRS += $(BLAS)/pack_layout.hpp $(BLAS)/panel.hpp $(BLAS)/repack.hpp
HDRS := $(VX_HDRS) $(BLAS)/pack_wmma.hpp $(BLAS)/plan.hpp $(BLAS)/resident_io.hpp \
        $(BLAS)/resident.hpp $(TEST_ROOT)/check.hpp $(TEST_ROOT)/vx_fixture.hpp
VX_CFLAGS += -std=c++17 -I$(LIB_ROOT)
CXXFLAGS += -I$(LIB_ROOT) -I$(TEST_ROOT)
KERNEL_LIB := vortex2

include ../../regression/common.mk

HOST_TEST_FLAGS := -std=c++17 -Wall -Wextra -Werror -pedantic -O1 -g1 \
                   -fsanitize=undefined -fno-sanitize-recover=all -I$(LIB_ROOT) -I$(TEST_ROOT)

.PHONY: packing-host
packing-host: test_packing
	./test_packing

test_packing: $(SRC_DIR)/test_packing.cpp $(BLAS)/pack_wmma.cpp $(HDRS)
	$(CXX) $(HOST_TEST_FLAGS) $(filter %.cpp,$^) -o $@

.PHONY: schedule-host
schedule-host: test_schedule
	./test_schedule

test_schedule: $(SRC_DIR)/test_schedule.cpp $(BLAS)/plan.cpp $(HDRS)
	$(CXX) $(HOST_TEST_FLAGS) $(filter %.cpp,$^) -o $@

.PHONY: repack-host gemm-host
repack-host: test_repack
	./test_repack

test_repack: $(SRC_DIR)/test_repack.cpp $(BLAS)/pack_wmma.cpp $(HDRS)
	$(CXX) $(HOST_TEST_FLAGS) $(filter %.cpp,$^) -o $@

gemm-host: packing-host schedule-host repack-host
