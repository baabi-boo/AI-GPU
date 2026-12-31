# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/runtime_b2/capi
B2 := $(ROOT_DIR)/sw/runtime_b2/capi
PUBLIC := $(VORTEX_HOME)/sw/runtime_b2/include
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(B2)/$(OUT)/libaigpu.so
TESTS := core concurrency graph memory tensor codec partition
PROGRAMS := $(addprefix $(OUT)/test_,$(TESTS))
CFLAGS += -std=c17 -pthread -Wall -Wextra -Wpedantic -Werror -I$(PUBLIC)
LDFLAGS += -L$(B2)/$(OUT) -Xlinker -rpath -Xlinker $(B2)/$(OUT) -laigpu -pthread
ifneq ($(strip $(SANITIZE)),)
CFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
LDFLAGS += -fsanitize=$(SANITIZE)
else
CFLAGS += -O2
endif

.PHONY: all library check
all: $(PROGRAMS)

library:
	$(MAKE) -C $(B2)

$(LIB): library
	@test -f $@

$(OUT)/test_%: $(SRC)/test_%.c $(SRC)/check.h $(LIB) Makefile
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -MMD -MP -MF $@.d $< $(LDFLAGS) -o $@

check: all
	@set -e; for test in $(PROGRAMS); do timeout 45s ./$$test; done
	python3 -B $(SRC)/symbols.py $(PUBLIC) $(LIB) $(PROGRAMS)

-include $(addsuffix .d,$(PROGRAMS))
