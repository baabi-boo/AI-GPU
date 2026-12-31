# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

PROJECT := experts_device
LIB_ROOT := $(VORTEX_HOME)/sw/libs
TEST_ROOT := $(VORTEX_HOME)/tests/libs
SRC_DIR := $(TEST_ROOT)/aigpu_experts
QUANT := $(LIB_ROOT)/aigpu_quant
BLAS := $(LIB_ROOT)/aigpu_blas
DNN := $(LIB_ROOT)/aigpu_dnn
FLASH := $(LIB_ROOT)/aigpu_flash
PAGED := $(FLASH)/paged
LATENT := $(FLASH)/latent
MOE := $(LIB_ROOT)/aigpu_moe
EXPERTS := $(MOE)/experts
COMMON := $(BLAS)/arena.cpp $(BLAS)/engine.cpp $(BLAS)/resident_io.cpp
SRCS := $(SRC_DIR)/test_device.cpp $(COMMON)
VX_SRCS := $(FLASH)/forward_device.cpp $(FLASH)/backward_device.cpp \
           $(PAGED)/paged_device.cpp $(LATENT)/latent_device.cpp \
           $(DNN)/map_device.cpp $(MOE)/routing_device.cpp $(EXPERTS)/experts_device.cpp
VX_HDRS := $(wildcard $(QUANT)/*.hpp $(FLASH)/*.hpp $(PAGED)/*.hpp $(LATENT)/*.hpp) \
           $(FLASH)/attention/broadcast.hpp \
           $(wildcard $(MOE)/*.hpp) $(addprefix $(EXPERTS)/,contract.hpp expand.hpp down.hpp \
             gate_pullback.hpp input_gradient.hpp parameter_gradient.hpp) \
           $(wildcard $(DNN)/*.hpp)
HDRS := $(VX_HDRS) $(TEST_ROOT)/tensor_fixture.hpp $(TEST_ROOT)/check.hpp $(TEST_ROOT)/vx_fixture.hpp \
        $(TEST_ROOT)/tensor_vx.hpp $(TEST_ROOT)/aigpu_moe/reference.hpp \
        $(wildcard $(BLAS)/*.hpp $(EXPERTS)/*.hpp $(SRC_DIR)/*.hpp)
VX_CFLAGS += -std=c++17 -I$(LIB_ROOT)
CXXFLAGS += -I$(LIB_ROOT) -I$(TEST_ROOT)
KERNEL_LIB := vortex2

include ../../regression/common.mk

HOST_TEST_FLAGS := -std=c++17 -Wall -Wextra -Werror -pedantic -O1 -g1 \
                   -fsanitize=undefined -fno-sanitize-recover=all -I$(LIB_ROOT) -I$(TEST_ROOT)
NATIVE := libaigpu_flash_native$(PROJECT_SUFFIX).so
NATIVE_SRCS := $(FLASH)/native.cpp $(COMMON)
NATIVE_HEADERS := $(FLASH)/native.h $(LATENT)/native.h $(EXPERTS)/native.h $(MOE)/training/native.h
TRAIN_HEADERS := $(wildcard $(MOE)/training/*.hpp)
NATIVE_FLAGS := -fPIC -fvisibility=hidden -fvisibility-inlines-hidden -pthread \
                -DAIGPU_FLASH_ENABLE_MLA -DAIGPU_FLASH_ENABLE_MOE

.PHONY: experts-host native python-simx
all: $(NATIVE)

experts-host: test_forward test_backward test_plan native-c train-c
	./test_forward
	./test_backward
	./test_plan
	LD_LIBRARY_PATH=.:$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./native-c
	LD_LIBRARY_PATH=.:$(RT_LIB_DIR):$(LD_LIBRARY_PATH) ./train-c
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) python3 -B $(SRC_DIR)/test_train.py ./$(NATIVE)

test_%: $(SRC_DIR)/test_%.cpp $(HDRS)
	$(CXX) $(HOST_TEST_FLAGS) $< -o $@

test_%.o: $(SRC_DIR)/test_%.c $(NATIVE_HEADERS)
	$(CC) -std=c17 -Wall -Wextra -Werror -pedantic -I$(LIB_ROOT) -c $< -o $@

%-c: test_%.o $(NATIVE)
	$(CC) $^ -Wl,-rpath-link=$(RT_LIB_DIR) -o $@

native: $(NATIVE) kernel.vxbin

$(NATIVE): $(NATIVE_SRCS) $(NATIVE_HEADERS) $(TRAIN_HEADERS) $(HDRS) $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $(NATIVE_FLAGS) -shared -Wl,--no-undefined $(NATIVE_SRCS) $(LDFLAGS) -o $@

python-simx: native runtime-simx
	LD_LIBRARY_PATH=$(VORTEX_RT_LIB):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  python3 -B $(SRC_DIR)/test_native.py ./$(NATIVE) kernel.vxbin
	LD_LIBRARY_PATH=$(VORTEX_RT_LIB):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx \
	  python3 -B $(SRC_DIR)/test_train.py ./$(NATIVE) kernel.vxbin
