# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

PROJECT := flash_device
LIB_ROOT := $(VORTEX_HOME)/sw/libs
TEST_ROOT := $(VORTEX_HOME)/tests/libs
SRC_DIR := $(TEST_ROOT)/aigpu_flash
QUANT := $(LIB_ROOT)/aigpu_quant
BLAS := $(LIB_ROOT)/aigpu_blas
DNN := $(LIB_ROOT)/aigpu_dnn
FLASH := $(LIB_ROOT)/aigpu_flash
SRCS := $(SRC_DIR)/test_device.cpp $(BLAS)/arena.cpp $(BLAS)/engine.cpp $(BLAS)/resident_io.cpp
VX_SRCS := $(FLASH)/forward_device.cpp $(FLASH)/backward_device.cpp
VX_HDRS := $(wildcard $(QUANT)/*.hpp) $(DNN)/activation.hpp $(DNN)/epilogue.hpp \
           $(FLASH)/attention/broadcast.hpp \
           $(DNN)/rows.hpp $(DNN)/summary.hpp $(DNN)/logits.hpp \
           $(FLASH)/geometry.hpp $(FLASH)/mask.hpp $(FLASH)/rotary.hpp $(FLASH)/scores.hpp \
           $(FLASH)/online.hpp $(FLASH)/forward.hpp $(FLASH)/split.hpp $(FLASH)/adjoint.hpp \
           $(FLASH)/gradients.hpp $(FLASH)/parameters.hpp
HDRS := $(VX_HDRS) $(TEST_ROOT)/tensor_fixture.hpp $(TEST_ROOT)/check.hpp $(TEST_ROOT)/vx_fixture.hpp \
        $(TEST_ROOT)/tensor_vx.hpp $(wildcard $(BLAS)/*.hpp $(FLASH)/*.hpp $(SRC_DIR)/*.hpp)
VX_CFLAGS += -std=c++17 -I$(LIB_ROOT)
CXXFLAGS += -I$(LIB_ROOT) -I$(TEST_ROOT)
KERNEL_LIB := vortex2

include ../../regression/common.mk

HOST_TEST_FLAGS := -std=c++17 -Wall -Wextra -Werror -pedantic -O1 -g1 \
                   -fsanitize=undefined -fno-sanitize-recover=all -I$(LIB_ROOT) -I$(TEST_ROOT)

.PHONY: flash-host
flash-host: test_geometry test_rotary test_forward test_backward test_plan
	./test_geometry
	./test_rotary
	./test_forward
	./test_backward
	./test_plan

test_%: $(SRC_DIR)/test_%.cpp $(HDRS)
	$(CXX) $(HOST_TEST_FLAGS) $< -o $@
