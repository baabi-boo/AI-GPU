# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/runtime_b2/capi_native
B2 := $(ROOT_DIR)/sw/runtime_b2/capi
PUBLIC := $(VORTEX_HOME)/sw/runtime_b2/include
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
NATIVE_DIR := $(B2)/$(OUT)/native
LIB := $(NATIVE_DIR)/libaigpu.so
VORTEX_RT_LIB ?= $(ROOT_DIR)/sw/runtime
PROGRAM := $(OUT)/test_native
CLIENTS := $(addprefix ../capi/$(OUT)/test_,core concurrency graph memory tensor codec partition)
SOURCES := main.c dma.c dispatch.c pipeline.c client.c
OBJECTS := $(patsubst %.c,$(OUT)/%.o,$(SOURCES))
CFLAGS += -std=c17 -pthread -Wall -Wextra -Wpedantic -Werror -I$(PUBLIC) \
          -I$(VORTEX_HOME)/sw/runtime/include
LDFLAGS += -L$(NATIVE_DIR) -L$(VORTEX_RT_LIB) \
           -Xlinker -rpath -Xlinker $(NATIVE_DIR) -laigpu -lvortex -pthread
ifneq ($(strip $(SANITIZE)),)
CFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
LDFLAGS += -fsanitize=$(SANITIZE)
else
CFLAGS += -O2
endif

.PHONY: all host library check-native kernel
all: $(PROGRAM)

host:
	$(MAKE) -C ../capi all

library: host
	$(MAKE) -C $(B2) NATIVE=1 VORTEX_RT_LIB=$(VORTEX_RT_LIB)

$(LIB): library
	@test -f $@

$(OUT)/%.o: $(SRC)/%.c Makefile
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -MMD -MP -c $< -o $@

$(PROGRAM): $(OBJECTS) $(LIB) Makefile
	$(CC) $(OBJECTS) $(LDFLAGS) -o $@

kernel:
	$(MAKE) -C ../native kernel.vxbin

check-native: $(PROGRAM) kernel
	@test "$(XLEN)" = 64 && test "$(PROFILE)" = "aigpu-b2-tile"
	@test -f $(VORTEX_RT_LIB)/libvortex-simx.so
	@set -e; export LD_LIBRARY_PATH=$(NATIVE_DIR):$(VORTEX_RT_LIB):$(LD_LIBRARY_PATH); \
	  for test in $(CLIENTS); do timeout 45s ./$$test; done; \
	  env -u VORTEX_DRIVER ./$(PROGRAM) --unset; \
	  VORTEX_DRIVER=simx timeout 120s ./$(PROGRAM) ../native/kernel.vxbin
	python3 -B $(SRC)/../capi/symbols.py --native $(PUBLIC) $(LIB) $(CLIENTS) $(PROGRAM)

-include $(OBJECTS:.o=.d)
