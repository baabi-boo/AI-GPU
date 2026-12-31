# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/tests/runtime_b2/drm
RUNTIME := $(ROOT_DIR)/sw/runtime_b2
DRIVER := $(ROOT_DIR)/sw/driver/aigpu_drm
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIBS := $(RUNTIME)/drm/$(OUT)/libaigpu_b2_drm.a $(RUNTIME)/$(OUT)/libaigpu_b2.a \
        $(DRIVER)/$(OUT)/libaigpu_drm_mock.a
CHECKS := $(addprefix $(OUT)/test_,device region program command soak cache survey page_move cache_graph)
CHECKS += $(addprefix $(OUT)/test_,checkpoint archive delta restore journal)
CXXFLAGS += -std=c++17 -pthread -Wall -Wextra -Wpedantic -Werror \
            -I$(VORTEX_HOME)/sw/runtime_b2/include -I$(VORTEX_HOME)/sw/driver/aigpu_drm/include
ifneq ($(strip $(SANITIZE)),)
CXXFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CXXFLAGS += -O2
endif

.PHONY: all check runtime
all: $(CHECKS)

runtime:
	$(MAKE) -C $(RUNTIME)/drm

$(LIBS): runtime
	@test -f $@

$(OUT)/test_%: $(SRC)/test_%.cpp $(LIBS) Makefile
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) -MMD -MP -MF $@.d $< $(LIBS) -o $@

check: all
	@set -e; for item in $(CHECKS); do timeout 120s ./$$item; done

-include $(addsuffix .d,$(CHECKS))
