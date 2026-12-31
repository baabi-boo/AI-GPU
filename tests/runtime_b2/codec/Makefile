# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/runtime_b2/codec
B2 := $(ROOT_DIR)/sw/runtime_b2
PUBLIC := $(VORTEX_HOME)/sw/runtime_b2/include
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(B2)/$(OUT)/libaigpu_b2.a
HOST := $(OUT)/test_codec
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror -I$(PUBLIC)
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CXXFLAGS += -O2
endif

VECTORS := $(VORTEX_HOME)/hw/dv/hbm_de/de_vectors.py
CORPUS := obj/stock.txt obj/frames.txt
RTL_DIR := $(VORTEX_HOME)/hw/rtl/de
RTL := $(addprefix $(RTL_DIR)/,VX_de_lz_parser.sv VX_de_deflate_parser.sv VX_de_top.sv)
VERILATOR ?= $(VERILATOR_PATH)/bin/verilator
SIM := $(abspath obj/rtl/test_port)
CAPI_DIR := $(B2)/capi/obj/release

.PHONY: all library check check-port
all: $(HOST)

library:
	$(MAKE) -C $(B2)

$(LIB): library
	@test -f $@

$(HOST): $(SRC)/host.cpp $(SRC)/corpus.hpp $(LIB) Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP $< $(LIB) -o $@

obj/stock.txt: $(VECTORS) Makefile
	@mkdir -p $(dir $@)
	python3 -I -B $< $@.part
	mv $@.part $@

obj/frames.txt: $(SRC)/vectors.py $(VECTORS) Makefile
	@mkdir -p $(dir $@)
	python3 -I -B $< $@.part
	mv $@.part $@

check: $(HOST) $(CORPUS)
	timeout 90s ./$(HOST) $(CORPUS)

# The Verilated model and both APIs link into a separate release executable.
check-port: $(CORPUS)
	@test -z "$(SANITIZE)"
	$(MAKE) -C $(B2)/capi NATIVE=0
	@mkdir -p $(dir $(SIM))
	env -u VERILATOR_BIN -u MAKEFLAGS $(VERILATOR) -Wall --assert -DASSERTIONS \
	  --cc --exe --build --top-module VX_de_top --Mdir $(dir $(SIM)) \
	  -j 1 -MAKEFLAGS "OBJCACHE= -W $(SRC)/rtl.cpp" -o $(SIM) -CFLAGS "-std=c++17 -I$(PUBLIC)" \
	  -LDFLAGS "$(LIB) -L$(CAPI_DIR) -laigpu -pthread" $(RTL) $(SRC)/rtl.cpp
	LD_LIBRARY_PATH=$(CAPI_DIR):$(LD_LIBRARY_PATH) timeout 180s $(SIM) $(CORPUS)

-include $(HOST).d
