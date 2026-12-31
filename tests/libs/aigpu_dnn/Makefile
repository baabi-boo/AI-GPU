# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

PROJECT := dnn_device
LIB_ROOT := $(VORTEX_HOME)/sw/libs
TEST_ROOT := $(VORTEX_HOME)/tests/libs
SRC_DIR := $(TEST_ROOT)/aigpu_dnn
QUANT := $(LIB_ROOT)/aigpu_quant
BLAS := $(LIB_ROOT)/aigpu_blas
DNN := $(LIB_ROOT)/aigpu_dnn
SRCS := $(SRC_DIR)/test_device.cpp $(BLAS)/arena.cpp $(BLAS)/engine.cpp $(BLAS)/resident_io.cpp
VX_SRCS := $(DNN)/rows_device.cpp $(DNN)/classification_device.cpp $(DNN)/cooperative_device.cpp
VX_HDRS := $(wildcard $(QUANT)/*.hpp) $(DNN)/activation.hpp $(DNN)/epilogue.hpp \
           $(DNN)/rows.hpp $(DNN)/summary.hpp $(DNN)/reduce.hpp $(DNN)/norm.hpp \
           $(DNN)/normalize.hpp $(DNN)/logits.hpp $(DNN)/softmax.hpp $(DNN)/targets.hpp \
           $(DNN)/cross_entropy.hpp $(DNN)/classifier.hpp $(DNN)/loss.hpp $(DNN)/cooperative.hpp \
           $(DNN)/cooperative_device.hpp $(DNN)/shards.hpp $(DNN)/score_gradient.hpp \
           $(DNN)/cooperative_gradient.hpp
HDRS := $(VX_HDRS) $(TEST_ROOT)/tensor_fixture.hpp $(TEST_ROOT)/check.hpp $(TEST_ROOT)/vx_fixture.hpp \
        $(TEST_ROOT)/tensor_vx.hpp $(wildcard $(BLAS)/*.hpp $(DNN)/*.hpp)
VX_CFLAGS += -std=c++17 -I$(LIB_ROOT)
CXXFLAGS += -I$(LIB_ROOT) -I$(TEST_ROOT)
KERNEL_LIB := vortex2

include ../../regression/common.mk

HOST_TEST_FLAGS := -std=c++17 -Wall -Wextra -Werror -pedantic -O1 -g1 \
                   -fsanitize=undefined -fno-sanitize-recover=all -I$(LIB_ROOT) -I$(TEST_ROOT)

.PHONY: dnn-host
dnn-host: test_reductions test_norm test_softmax test_entropy test_shards
	./test_reductions
	./test_norm
	./test_softmax
	./test_entropy
	./test_shards

test_%: $(SRC_DIR)/test_%.cpp $(HDRS)
	$(CXX) $(HOST_TEST_FLAGS) $< -o $@
