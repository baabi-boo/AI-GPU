# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/driver/aigpu_drm/attest
DRIVER := $(ROOT_DIR)/sw/driver/aigpu_drm
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIBS := $(DRIVER)/attest/$(OUT)/libaigpu_attest.a $(DRIVER)/$(OUT)/libaigpu_drm_mock.a
TESTS := $(addprefix $(OUT)/test_,provider policy wire ledger abi)
FLAGS := -D_POSIX_C_SOURCE=200809L -Wall -Wextra -Werror -Wpedantic -pthread
FLAGS += -I$(VORTEX_HOME)/sw/driver/aigpu_drm/include $(shell pkg-config --cflags libcrypto)
CRYPTO := $(shell pkg-config --libs libcrypto)
ifneq ($(strip $(SANITIZE)),)
FLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
FLAGS += -O2
endif

.PHONY: all check provider
all: $(TESTS)

provider:
	$(MAKE) -C $(DRIVER)/attest

$(LIBS): provider
	@test -f $@

$(OUT)/test_%: $(SRC)/test_%.c $(LIBS) Makefile
	@mkdir -p $(dir $@)
	$(CC) -std=c17 $(CFLAGS) $(FLAGS) -MMD -MP -MF $@.d $< $(LIBS) $(CRYPTO) -o $@

$(OUT)/test_abi: $(SRC)/test_abi.cpp $(LIBS) Makefile
	@mkdir -p $(dir $@)
	$(CXX) -std=c++17 $(CXXFLAGS) $(FLAGS) -MMD -MP -MF $@.d $< $(LIBS) $(CRYPTO) -o $@

check: all
	@set -e; for test in $(TESTS); do timeout 120s ./$$test; done

-include $(addsuffix .d,$(TESTS))
