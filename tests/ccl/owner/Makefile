# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

.DEFAULT_GOAL := check-host
CCL := $(VORTEX_HOME)/sw/ccl
SRC := $(VORTEX_HOME)/tests/ccl/owner
LIB := $(ROOT_DIR)/sw/ccl/owner
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
HOST := $(LIB)/$(OUT)/libaigpu_ccl_owner.so
DEVICE := $(LIB)/$(OUT)-simx/libaigpu_ccl_owner.so
CLIENT := -std=c17 -Wall -Wextra -Werror -Wpedantic -I$(CCL)/include
LIBS_SRC := $(VORTEX_HOME)/sw/libs
UNIT := -std=c++17 -Wall -Wextra -Werror -Wpedantic -I$(CCL)/include -I$(CCL)/owner -I$(LIBS_SRC)
ifneq ($(strip $(SANITIZE)),)
EXTRA := -O1 -g1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
EXTRA := -O2
endif

PROJECT := owner_scan
SRCS := $(SRC)/compare.cpp
VX_SRCS := $(CCL)/owner/owner_kernel.cpp
VX_HDRS := $(CCL)/include/aigpu/ccl.h $(CCL)/include/aigpu/ccl/owner.h \
           $(addprefix $(CCL)/include/aigpu/ccl/,scalars.hpp detail/value.hpp) \
           $(addprefix $(LIBS_SRC)/aigpu_quant/,core.hpp formats.hpp) \
           $(addprefix $(CCL)/owner/,job.hpp columns.hpp heap.hpp accumulator.hpp)
VX_CFLAGS += -std=c++17 -ffp-contract=off -fno-math-errno -I$(CCL)/include -I$(LIBS_SRC)
CXXFLAGS += -I$(CCL)/include -pthread
HDRS := $(DEVICE) $(VX_HDRS)
LDFLAGS += -L$(dir $(DEVICE)) -laigpu_ccl_owner -Xlinker -rpath -Xlinker $(dir $(DEVICE)) -pthread
KERNEL_LIB := vortex2

include ../../regression/common.mk

.PHONY: libraries native-libs check-host check-native check-python check-python-simx
libraries:
	$(MAKE) -C $(LIB) NATIVE=0

native-libs:
	$(MAKE) -C $(LIB) NATIVE=1

$(HOST): libraries
	@test -f $@

$(DEVICE): native-libs
	@test -f $@

vx_start.o kernel.elf: Makefile

$(OUT)/client: $(SRC)/client.c $(VX_HDRS) $(HOST) Makefile
	@mkdir -p $(dir $@)
	$(CC) $(CLIENT) $(EXTRA) $< -L$(dir $(HOST)) -laigpu_ccl_owner -lm -o $@

$(OUT)/typed: $(SRC)/typed.c $(VX_HDRS) $(HOST) Makefile
	@mkdir -p $(dir $@)
	$(CC) $(CLIENT) $(EXTRA) $< -L$(dir $(HOST)) -laigpu_ccl_owner -lm -o $@

$(OUT)/unit: $(SRC)/unit.cpp $(VX_HDRS) $(CCL)/owner/internal.hpp $(HOST) Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(UNIT) $(EXTRA) $< $(LIB)/$(OUT)/output.o -L$(dir $(HOST)) \
	  -laigpu_ccl_owner -pthread -o $@

$(OUT)/compare: $(SRCS) $(DEVICE) $(VX_HDRS) Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(UNIT) $(EXTRA) $< $(LDFLAGS) -Xlinker -rpath-link -Xlinker $(RT_LIB_DIR) -o $@

check-host: $(OUT)/unit $(OUT)/client $(OUT)/typed
	LD_LIBRARY_PATH=$(dir $(HOST)):$(LD_LIBRARY_PATH) timeout 240s ./$(OUT)/unit
	LD_LIBRARY_PATH=$(dir $(HOST)):$(LD_LIBRARY_PATH) timeout 240s ./$(OUT)/client
	LD_LIBRARY_PATH=$(dir $(HOST)):$(LD_LIBRARY_PATH) timeout 240s ./$(OUT)/typed

check-python: $(HOST)
	PYTHONPATH=$(CCL)/python:$(PYTHONPATH) AIGPU_OWNER_LIBRARY=$(HOST) AIGPU_OWNER_IMAGE= \
	  OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
	  timeout 240s python3 -B -W error -X faulthandler $(SRC)/oracle.py
	PYTHONPATH=$(CCL)/python:$(PYTHONPATH) AIGPU_OWNER_LIBRARY=$(HOST) AIGPU_OWNER_IMAGE= \
	  OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
	  timeout 240s python3 -B -W error -X faulthandler $(SRC)/typed_oracle.py
	PYTHONPATH=$(CCL)/python:$(PYTHONPATH) AIGPU_OWNER_LIBRARY=$(HOST) AIGPU_OWNER_IMAGE= \
	  OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
	  timeout 240s python3 -B -W error -X faulthandler $(SRC)/partition.py

check-python-simx: $(DEVICE) kernel.vxbin
	@test "$(XLEN)" = 64 && test "$(PROFILE)" = "aigpu-b2-tile"
	@test -f $(RT_LIB_DIR)/libvortex-simx.so
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
	  OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONPATH=$(CCL)/python:$(PYTHONPATH) \
	  AIGPU_OWNER_LIBRARY=$(DEVICE) AIGPU_OWNER_IMAGE=$(CURDIR)/kernel.vxbin \
	  timeout 720s python3 -B -W error -X faulthandler $(SRC)/oracle.py
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
	  OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONPATH=$(CCL)/python:$(PYTHONPATH) \
	  AIGPU_OWNER_LIBRARY=$(DEVICE) AIGPU_OWNER_IMAGE=$(CURDIR)/kernel.vxbin \
	  timeout 720s python3 -B -W error -X faulthandler $(SRC)/typed_oracle.py
	LD_LIBRARY_PATH=$(RT_LIB_DIR):$(LD_LIBRARY_PATH) VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank \
	  OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONPATH=$(CCL)/python:$(PYTHONPATH) \
	  AIGPU_OWNER_LIBRARY=$(DEVICE) AIGPU_OWNER_IMAGE=$(CURDIR)/kernel.vxbin \
	  timeout 720s python3 -B -W error -X faulthandler $(SRC)/partition.py

check-native: $(OUT)/client $(OUT)/typed $(OUT)/compare kernel.vxbin
	@test "$(XLEN)" = 64 && test "$(PROFILE)" = "aigpu-b2-tile"
	@test -f $(RT_LIB_DIR)/libvortex-simx.so
	LD_LIBRARY_PATH=$(dir $(DEVICE)):$(RT_LIB_DIR):$(LD_LIBRARY_PATH) \
	  VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank timeout 720s ./$(OUT)/client kernel.vxbin
	LD_LIBRARY_PATH=$(dir $(DEVICE)):$(RT_LIB_DIR):$(LD_LIBRARY_PATH) \
	  VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank timeout 720s ./$(OUT)/typed kernel.vxbin
	LD_LIBRARY_PATH=$(dir $(DEVICE)):$(RT_LIB_DIR):$(LD_LIBRARY_PATH) \
	  VORTEX_DRIVER=simx VORTEX_DRAM_MODEL=bank timeout 720s ./$(OUT)/compare kernel.vxbin
