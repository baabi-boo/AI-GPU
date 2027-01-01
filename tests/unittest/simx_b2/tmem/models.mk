# SPDX-License-Identifier: Apache-2.0

TMEM_DIR := $(RTL)/tmem
TMEM_RTL := $(TMEM_DIR)/VX_tmem_pkg.sv
TMEM_ADDRESS := obj/tmaddr/VTAddress__ALL.a
TMEM_LAYOUT := obj/tmlayout/VTLayout__ALL.a
TMEM_ARCHIVES := $(TMEM_ADDRESS) $(TMEM_LAYOUT)
$(TMEM_ARCHIVES): EXTRA_VFLAGS := -DSIMULATION -I$(RTL) -I$(ROOT_DIR)/hw
$(TMEM_ARCHIVES): $(TMEM_RTL) $(RTL)/VX_platform.vh $(RTL)/VX_scope.vh $(TEST)/tmem/models.mk

$(TMEM_ADDRESS): NAME := VTAddress
$(TMEM_ADDRESS): TOP := VX_tmem_swizzle_addr
$(TMEM_ADDRESS): $(TMEM_DIR)/banks/VX_tmem_swizzle_addr.sv
$(TMEM_LAYOUT): NAME := VTLayout
$(TMEM_LAYOUT): TOP := VX_tmem_layout_xform
$(TMEM_LAYOUT): $(TMEM_DIR)/ctrl/VX_tmem_layout_xform.sv

TMEM_RT := obj/tmaddr/verilated.o obj/tmaddr/verilated_threads.o
$(TMEM_RT): $(TMEM_ADDRESS)
	$(MAKE) -C $(@D) -f VTAddress.mk OBJCACHE= $(@F)

TMEM_MAPPERS := obj/common/tmem/location.o obj/common/tmem/lanes.o \
                obj/tmem/mapper.o obj/tmem/formatter.o obj/tmem/stream.o
obj/tests/tmem/layout_rtl.o: $(TEST)/tmem/layout_rtl.cpp $(TMEM_ADDRESS) $(TMEM_LAYOUT) obj/flags
	@mkdir -p $(@D)
	$(CXX) $(FLAGS) $(VTFLAGS) -isystem obj/tmaddr -isystem obj/tmlayout -MMD -MP -c $< -o $@

obj/tmem_layout_rtl: obj/tests/tmem/layout_rtl.o $(TMEM_MAPPERS) $(TMEM_ADDRESS) $(TMEM_LAYOUT) $(TMEM_RT)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/tmem_layout: obj/tests/tmem/layout.o $(TMEM_MAPPERS)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

.PHONY: run-tmem-layout run-tmem
all: obj/tmem_layout obj/tmem_layout_rtl
run: run-tmem
run-tmem: run-tmem-layout
run-tmem-layout: obj/tmem_layout obj/tmem_layout_rtl
	./obj/tmem_layout
	./obj/tmem_layout_rtl

-include $(wildcard obj/common/tmem/*.d obj/tmem/*.d)

include $(TEST)/tmem/storage.mk
include $(TEST)/tmem/routes.mk
