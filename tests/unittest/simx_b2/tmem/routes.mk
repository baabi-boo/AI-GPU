# SPDX-License-Identifier: Apache-2.0

TMEM_SELECT := obj/tmselect/VTReadSelect__ALL.a obj/tmwselect/VTWriteSelect__ALL.a
TMEM_READ := obj/tmread/VTRead__ALL.a obj/tmdelay/VTReadDelay__ALL.a
TMEM_WRITE := obj/tmwrite/VTWrite__ALL.a
TMEM_FORWARD := obj/tmfwd/VTForward__ALL.a
TMEM_ROUTES := $(TMEM_SELECT) $(TMEM_READ) $(TMEM_WRITE) $(TMEM_FORWARD)
TMEM_ARCHIVES += $(TMEM_ROUTES)

$(TMEM_ROUTES): EXTRA_VFLAGS := $(NOC_VFLAGS)
$(TMEM_ROUTES): $(TMEM_RTL) $(RTL)/VX_platform.vh $(RTL)/VX_scope.vh $(TEST)/tmem/routes.mk
$(TMEM_SELECT): TOP := VX_tmem_bank_conflict
$(TMEM_SELECT): $(TMEM_BANKS)/VX_tmem_bank_conflict.sv
$(firstword $(TMEM_SELECT)): NAME := VTReadSelect
$(lastword $(TMEM_SELECT)): NAME := VTWriteSelect
$(lastword $(TMEM_SELECT)): PARAMS := -GIS_WRITE=1

$(TMEM_READ): TOP := VX_tmem_rd_xbar
$(TMEM_READ): $(TMEM_BANKS)/VX_tmem_rd_xbar.sv
$(firstword $(TMEM_READ)): NAME := VTRead
$(lastword $(TMEM_READ)): NAME := VTReadDelay
$(lastword $(TMEM_READ)): PARAMS := -GBANK_LAT=3
$(TMEM_WRITE): NAME := VTWrite
$(TMEM_WRITE): TOP := VX_tmem_wr_xbar
$(TMEM_WRITE): $(TMEM_BANKS)/VX_tmem_wr_xbar.sv
$(TMEM_FORWARD): NAME := VTForward
$(TMEM_FORWARD): TOP := VX_tmem_rw_bypass
$(TMEM_FORWARD): $(TMEM_BANKS)/VX_tmem_rw_bypass.sv

TMEM_NETWORK := obj/common/tmem/location.o obj/common/tmem/transfer.o \
                obj/tmem/conflicts.o obj/tmem/routes.o obj/tmem/forward.o
TMEM_ROUTES_INC := $(foreach dir,$(dir $(TMEM_ROUTES)),-isystem $(dir))
obj/tests/tmem/routes_rtl.o: $(TEST)/tmem/routes_rtl.cpp $(TMEM_ROUTES) obj/flags
	@mkdir -p $(@D)
	$(CXX) $(FLAGS) $(VTFLAGS) $(TMEM_ROUTES_INC) -MMD -MP -c $< -o $@

obj/tmem_routes_rtl: obj/tests/tmem/routes_rtl.o $(TMEM_NETWORK) $(TMEM_ROUTES) $(TMEM_RT)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/tmem_routes: obj/tests/tmem/routes.o $(TMEM_NETWORK)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

.PHONY: run-tmem-routes
all: obj/tmem_routes obj/tmem_routes_rtl
run-tmem: run-tmem-routes
run-tmem-routes: obj/tmem_routes obj/tmem_routes_rtl
	./obj/tmem_routes
	./obj/tmem_routes_rtl
