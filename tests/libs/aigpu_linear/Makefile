# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

PROJECT := linear_device
LIB_ROOT := $(VORTEX_HOME)/sw/libs
TEST_ROOT := $(VORTEX_HOME)/tests/libs
SRC_DIR := $(TEST_ROOT)/aigpu_linear
QUANT := $(LIB_ROOT)/aigpu_quant
BLAS := $(LIB_ROOT)/aigpu_blas
DNN := $(LIB_ROOT)/aigpu_dnn
SRCS := $(SRC_DIR)/test_device.cpp $(BLAS)/arena.cpp $(BLAS)/engine.cpp $(BLAS)/resident_io.cpp \
        $(BLAS)/training.cpp
VX_SRCS := $(QUANT)/tensor_device.cpp $(BLAS)/linear_device.cpp $(DNN)/map_device.cpp \
           $(BLAS)/warp_vector_device.cpp
VX_HDRS := $(wildcard $(QUANT)/*.hpp $(DNN)/*.hpp) $(BLAS)/structured.hpp \
           $(BLAS)/dot.hpp $(BLAS)/linear.hpp $(BLAS)/warp_vector.hpp
HDRS := $(VX_HDRS) $(TEST_ROOT)/tensor_fixture.hpp $(TEST_ROOT)/check.hpp $(TEST_ROOT)/vx_fixture.hpp \
        $(TEST_ROOT)/tensor_vx.hpp $(wildcard $(BLAS)/*.hpp)
VX_CFLAGS += -std=c++17 -I$(LIB_ROOT)
CXXFLAGS += -I$(LIB_ROOT) -I$(TEST_ROOT)
KERNEL_LIB := vortex2

include ../../regression/common.mk

HOST_TEST_FLAGS := -std=c++17 -Wall -Wextra -Werror -pedantic -O1 -g1 \
                   -fsanitize=undefined -fno-sanitize-recover=all -I$(LIB_ROOT) -I$(TEST_ROOT)
.PHONY: tensor-host linear-host
linear-host: tensor-host test_linear test_functions test_layer
	./test_linear
	./test_functions
	./test_layer

tensor-host: test_tensor
	./test_tensor

test_%: $(SRC_DIR)/test_%.cpp $(HDRS)
	$(CXX) $(HOST_TEST_FLAGS) $< -o $@
