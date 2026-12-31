# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/driver/aigpu_drm
DRIVER := $(ROOT_DIR)/sw/driver/aigpu_drm
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(DRIVER)/$(OUT)/libaigpu_drm_mock.a
TESTS := $(addprefix $(OUT)/test_,pci control events concurrent objects vm transfer managed tier trim tier_client balance service pager service_client block checkpoint packets queues dispatch executor sensor health recovery monitor abi)
FLAGS := -D_POSIX_C_SOURCE=200809L -Wall -Wextra -Werror -Wpedantic -pthread
FLAGS += -I$(VORTEX_HOME)/sw/driver/aigpu_drm/include
ifneq ($(strip $(SANITIZE)),)
FLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
FLAGS += -O2
endif

.PHONY: all check driver
all: $(TESTS)

driver:
	$(MAKE) -C $(DRIVER)

$(LIB): driver
	@test -f $@

$(OUT)/test_%: $(SRC)/test_%.c $(LIB) Makefile
	@mkdir -p $(dir $@)
	$(CC) -std=c17 $(CFLAGS) $(FLAGS) -MMD -MP -MF $@.d $< $(LIB) -o $@

$(OUT)/test_abi: $(SRC)/test_abi.cpp $(LIB) Makefile
	@mkdir -p $(dir $@)
	$(CXX) -std=c++17 $(CXXFLAGS) $(FLAGS) -MMD -MP -MF $@.d $< $(LIB) -o $@

check: all
	@set -e; for test in $(TESTS); do timeout 120s ./$$test; done

-include $(addsuffix .d,$(TESTS))

.PHONY: compat
COMPAT_CFLAGS ?= -m32
compat:
	$(CC) -std=c17 -ffreestanding -fsyntax-only -Wall -Wextra -Werror -Wpedantic $(COMPAT_CFLAGS) \
	  -I$(VORTEX_HOME)/sw/driver/aigpu_drm/include $(SRC)/compat.c
