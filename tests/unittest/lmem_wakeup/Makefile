# SPDX-License-Identifier: Apache-2.0
# Use the simulator's own includes, link dependencies and configuration stamp.
ifeq ($(LMEM_TEST),1)
LMEM_OBJ := $(OBJ_DIR)/tests/lmem_wakeup.o
LMEM_BIN := $(DESTDIR)/lmem_wakeup

-include $(LMEM_OBJ:.o=.d)

$(LMEM_OBJ): $(VORTEX_HOME)/tests/unittest/lmem_wakeup/main.cpp $(CONFIG_FILE)
	@mkdir -p $(@D)
	$(CXX) $(CXXFLAGS) -c $< -o $@

LMEM_DEPS := $(OBJ_DIR)/sim_common/mem.o $(OBJ_DIR)/mem/local_mem.o
LMEM_DEPS += $(filter $(OBJ_DIR)/amo/amo_unit.o,$(OBJS))

$(LMEM_BIN): $(LMEM_DEPS) $(LMEM_OBJ)
	$(CXX) $(CXXFLAGS) $^ $(LDFLAGS) -o $@

.PHONY: build-lmem-wakeup
build-lmem-wakeup: $(LMEM_BIN)
else
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

.PHONY: all run clean
all:
	$(MAKE) -C $(ROOT_DIR)/sim/simx -f Makefile -f $(CURDIR)/Makefile \
		LMEM_TEST=1 DESTDIR=$(CURDIR) build-lmem-wakeup

run: all
	./lmem_wakeup

clean:
	rm -rf obj simx_config.stamp lmem_wakeup
endif
