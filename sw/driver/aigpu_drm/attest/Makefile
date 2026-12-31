# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../../..)
include $(ROOT_DIR)/config.mk

DRIVER := $(VORTEX_HOME)/sw/driver/aigpu_drm
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(OUT)/libaigpu_attest.a
OBJECTS := $(addprefix $(OUT)/,measure.o enroll.o policy.o verify.o verifier.o)
CFLAGS += -std=c17 -D_POSIX_C_SOURCE=200809L -Wall -Wextra -Werror -Wpedantic -fPIC -pthread
CFLAGS += -I$(DRIVER)/include $(shell pkg-config --cflags libcrypto)
ifneq ($(strip $(SANITIZE)),)
CFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CFLAGS += -O2
endif

.PHONY: all driver
all: driver $(LIB)
driver:
	$(MAKE) -C ..

$(OUT)/%.o: $(DRIVER)/attest/%.c Makefile
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -MMD -MP -c $< -o $@

$(LIB): $(OBJECTS)
	$(AR) rcs $@ $^

-include $(OBJECTS:.o=.d)
