# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

.DEFAULT_GOAL := int8-host
TEST_ROOT := $(VORTEX_HOME)/tests/libs
TEST_SRC := $(TEST_ROOT)/aigpu_blas
LIB_ROOT := $(VORTEX_HOME)/sw/libs
BLAS := $(LIB_ROOT)/aigpu_blas
QUANT := $(LIB_ROOT)/aigpu_quant
HOST_FLAGS := -std=c++17 -Wall -Wextra -Werror -pedantic -O1 -g1 -fsanitize=undefined \
  -fno-sanitize-recover=all -I$(LIB_ROOT) -I$(TEST_ROOT)
INT8_HEADERS := $(BLAS)/int8.hpp $(BLAS)/cold_pair.hpp $(QUANT)/core.hpp $(QUANT)/formats.hpp

.PHONY: int8-host
int8-host: test_int8 test_cold_capture
	./test_int8
	python3 -I -B $(TEST_SRC)/test_wire.py

test_int8: $(TEST_SRC)/test_int8.cpp $(BLAS)/cold_pair.cpp $(INT8_HEADERS) $(TEST_ROOT)/check.hpp Makefile
	$(CXX) $(HOST_FLAGS) $(filter %.cpp,$^) -lz -o $@

test_cold_capture: $(TEST_SRC)/test_cold_capture.cpp $(BLAS)/cold_pair.cpp $(INT8_HEADERS) $(TEST_ROOT)/check.hpp Makefile
	$(CXX) $(HOST_FLAGS) $(filter %.cpp,$^) -o $@
