# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

PROJECT := paged_device
LIB_ROOT := $(VORTEX_HOME)/sw/libs
TEST_ROOT := $(VORTEX_HOME)/tests/libs
SRC_DIR := $(TEST_ROOT)/aigpu_paged
QUANT := $(LIB_ROOT)/aigpu_quant
BLAS := $(LIB_ROOT)/aigpu_blas
DNN := $(LIB_ROOT)/aigpu_dnn
FLASH := $(LIB_ROOT)/aigpu_flash
PAGED := $(FLASH)/paged
COMMON := $(BLAS)/arena.cpp $(BLAS)/engine.cpp $(BLAS)/resident_io.cpp
SRCS := $(SRC_DIR)/test_device.cpp $(COMMON)
VX_SRCS := $(FLASH)/forward_device.cpp $(PAGED)/paged_device.cpp
VX_HDRS := $(wildcard $(QUANT)/*.hpp) $(DNN)/activation.hpp $(DNN)/epilogue.hpp \
           $(FLASH)/attention/broadcast.hpp \
           $(DNN)/rows.hpp $(DNN)/summary.hpp $(DNN)/logits.hpp \
           $(FLASH)/geometry.hpp $(FLASH)/mask.hpp $(FLASH)/rotary.hpp $(FLASH)/scores.hpp \
           $(FLASH)/online.hpp $(FLASH)/forward.hpp $(FLASH)/split.hpp \
           $(PAGED)/table.hpp $(PAGED)/read.hpp $(PAGED)/write.hpp $(PAGED)/packed.hpp
HDRS := $(VX_HDRS) $(TEST_ROOT)/tensor_fixture.hpp $(TEST_ROOT)/check.hpp $(TEST_ROOT)/vx_fixture.hpp \
        $(TEST_ROOT)/tensor_vx.hpp $(TEST_ROOT)/aigpu_flash/reference.hpp \
        $(wildcard $(BLAS)/*.hpp $(FLASH)/*.hpp $(PAGED)/*.hpp $(SRC_DIR)/*.hpp)
VX_CFLAGS += -std=c++17 -I$(LIB_ROOT)
CXXFLAGS += -I$(LIB_ROOT) -I$(TEST_ROOT)
KERNEL_LIB := vortex2

include ../../regression/common.mk

HOST_TEST_FLAGS := -std=c++17 -Wall -Wextra -Werror -pedantic -O1 -g1 \
                   -fsanitize=undefined -fno-sanitize-recover=all -I$(LIB_ROOT) -I$(TEST_ROOT)
NATIVE := libaigpu_flash_native$(PROJECT_SUFFIX).so
NATIVE_SRCS := $(FLASH)/native.cpp $(COMMON)
NATIVE_FLAGS := -fPIC -fvisibility=hidden -fvisibility-inlines-hidden -pthread

.PHONY: paged-host native python-simx
paged-host: test_pages test_updates test_packed native-c
	./test_pages
	./test_updates
	./test_packed
	LD_LIBRARY_PATH=.:$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./native-c

test_%: $(SRC_DIR)/test_%.cpp $(HDRS)
	$(CXX) $(HOST_TEST_FLAGS) $< -o $@

test_native.o: $(SRC_DIR)/test_native.c $(FLASH)/native.h
	$(CC) -std=c17 -Wall -Wextra -Werror -pedantic -I$(LIB_ROOT) -c $< -o $@

native-c: test_native.o $(NATIVE)
	$(CC) $^ -Wl,-rpath-link=$(RT_LIB_DIR) -o $@

native: $(NATIVE) kernel.vxbin

$(NATIVE): $(NATIVE_SRCS) $(FLASH)/native.h $(HDRS) $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $(NATIVE_FLAGS) -shared -Wl,--no-undefined $(NATIVE_SRCS) $(LDFLAGS) -o $@

python-simx: native runtime-simx
	LD_LIBRARY_PATH=$(VORTEX_RT_LIB):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  python3 $(SRC_DIR)/test_native.py ./$(NATIVE) kernel.vxbin
