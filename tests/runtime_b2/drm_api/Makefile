# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/runtime_b2/drm_api
B2 := $(ROOT_DIR)/sw/runtime_b2/drm_api
PUBLIC := $(VORTEX_HOME)/sw/runtime_b2/include
DRIVER := $(VORTEX_HOME)/sw/driver/aigpu_drm/include
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(B2)/$(OUT)/libaigpu_drm.so
BASE := $(ROOT_DIR)/sw/runtime_b2/capi/$(OUT)/libaigpu.so
HOST := core concurrency graph memory tensor codec partition
TESTS := control transfer cache program move bridge image journal races
PROGRAMS := $(addprefix $(OUT)/test_,$(TESTS))
BASE_TESTS := $(addprefix $(OUT)/host_,$(HOST))
CFLAGS += -std=c17 -pthread -Wall -Wextra -Wpedantic -Werror -I$(PUBLIC) -I$(DRIVER)
LDFLAGS += -L$(B2)/$(OUT) -Xlinker -rpath -Xlinker $(B2)/$(OUT) -laigpu_drm -pthread
ifneq ($(strip $(SANITIZE)),)
CFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
LDFLAGS += -fsanitize=$(SANITIZE)
else
CFLAGS += -O2
endif

.PHONY: all library check
all: $(PROGRAMS) $(BASE_TESTS)

library:
	$(MAKE) -C $(B2)

$(LIB): library
	@test -f $@

$(OUT)/test_%: $(SRC)/test_%.c $(LIB) Makefile
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -MMD -MP -MF $@.d $< $(LDFLAGS) -o $@

$(OUT)/host_%: $(SRC)/../capi/test_%.c $(LIB) Makefile
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -MMD -MP -MF $@.d $< $(LDFLAGS) -o $@

check: all
	@set -e; for test in $(PROGRAMS) $(BASE_TESTS); do timeout 90s ./$$test; done
	python3 -B $(SRC)/abi.py $(PUBLIC) $(LIB) $(BASE) $(PROGRAMS) -- $(BASE_TESTS)

-include $(addsuffix .d,$(PROGRAMS) $(BASE_TESTS))
