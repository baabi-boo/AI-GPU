# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

.DEFAULT_GOAL := quant-host
TEST_ROOT := $(VORTEX_HOME)/tests/libs
TEST_SRC := $(TEST_ROOT)/aigpu_moe_dnn
LIB_ROOT := $(VORTEX_HOME)/sw/libs
QUANT := $(LIB_ROOT)/aigpu_quant
AF4S := $(QUANT)/fp4_sparse
HOST_FLAGS := -std=c++17 -Wall -Wextra -Werror -pedantic -O1 -g1 -fsanitize=undefined \
  -fno-sanitize-recover=all -I$(LIB_ROOT) -I$(TEST_ROOT)
QUANT_HEADERS := $(wildcard $(QUANT)/*.hpp $(AF4S)/*.hpp $(AF4S)/tcu_layout/*.hpp)
QUANT_SOURCES := $(TEST_SRC)/test_quant.cpp $(QUANT)/af4s_matrix.cpp \
  $(AF4S)/af4s.cpp $(AF4S)/tcu_layout/mxfp4_b_layout.cpp

.PHONY: quant-host
quant-host: test_quant
	./test_quant

test_quant: $(QUANT_SOURCES) $(QUANT_HEADERS) $(TEST_ROOT)/check.hpp Makefile
	$(CXX) $(HOST_FLAGS) $(QUANT_SOURCES) -o $@
