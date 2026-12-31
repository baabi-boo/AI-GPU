# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

TEST := $(VORTEX_HOME)/tests/unittest/simx_b2
SIM := $(VORTEX_HOME)/sim/simx/b2
COMMON := $(SIM_COMMON_DIR)/b2
RTL := $(VORTEX_HOME)/hw/rtl
VERILATOR := $(VERILATOR_PATH)/bin/verilator
export VERILATOR_ROOT := $(VERILATOR_PATH)/share/verilator
VINC := $(VERILATOR_ROOT)/include
FLAGS := -std=c++17 -O2 -g -Wall -Wextra -Werror -pedantic -pthread
FLAGS += -I$(COMMON) -I$(SIM) -I$(TEST) -I$(SIM_COMMON_DIR) -I$(SW_COMMON_DIR)
FLAGS += -I$(ROOT_DIR)/sw -I$(ROOT_DIR)/hw $(CONFIGS) $(CXXFLAGS)
VTFLAGS := -isystem $(VINC) -isystem $(VINC)/vltstd
HBM_CORE := obj/common/hbm.o obj/common/secded.o obj/hbm/scheduler.o obj/hbm/controller.o
HBM_MODEL := $(HBM_CORE) obj/hbm/media.o obj/hbm/device.o obj/hbm/experiment.o obj/hbm/trace.o
HBM_RTL := $(addprefix $(RTL)/hbm3e/VX_hbm3e_,controller.sv scheduler.sv secded.sv)
HBM_SMALL := -GCHANNELS=1 -GBANKS=4 -GGROUPS=2 -GSLOTS=3 -GTOKEN_GENERATION_BITS=2 \
             -GT_REFI=91 -GAGE_LIMIT=5 -GT_RCD=2 -GT_RAS=5 -GT_RP=3 -GT_FAW=13 \
             -GT_RRD_S=1 -GT_RRD_L=3 -GT_CCD_S=1 -GT_CCD_L=2 -GT_RFC_PB=9

.PHONY: all run rtl-hbm clean FORCE
all: obj/hbm_replay obj/hbm_native obj/hbm_rtl obj/hbm_small_rtl
run: all
	python3 $(TEST)/hbm/replay.py ./obj/hbm_replay
	./obj/hbm_native
	./obj/hbm_rtl
	./obj/hbm_small_rtl

rtl-hbm: obj/hbm_rtl obj/hbm_small_rtl
	./obj/hbm_rtl
	./obj/hbm_small_rtl

# Keep host flags and generated configuration aligned between rebuilds.
obj/flags: FORCE
	@mkdir -p $(@D)
	@printf '%s\n' "$(CXX)" "$(FLAGS)" "$(LDFLAGS)" "$(VERILATOR_ROOT)" > $@.tmp
	@cmp -s $@ $@.tmp || mv $@.tmp $@

obj/common/%.o: $(COMMON)/%.cpp obj/flags
	@mkdir -p $(@D)
	$(CXX) $(FLAGS) -MMD -MP -c $< -o $@

obj/%.o: $(SIM)/%.cpp obj/flags
	@mkdir -p $(@D)
	$(CXX) $(FLAGS) -MMD -MP -c $< -o $@

obj/tests/%.o: $(TEST)/%.cpp obj/flags
	@mkdir -p $(@D)
	$(CXX) $(FLAGS) -MMD -MP -c $< -o $@

obj/hbm_replay: obj/hbm/replay.o obj/common/records.o $(HBM_MODEL)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/hbm_native: obj/tests/hbm/native.o $(HBM_MODEL)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

# Keep the generated units outside every model translation unit.
obj/short/VController__ALL.a: PARAMS := $(HBM_SMALL)
obj/short/VController__ALL.a obj/default/VController__ALL.a: $(HBM_RTL) Makefile obj/flags
	@mkdir -p $(@D)
	$(VERILATOR) --cc --assert --top-module VX_hbm3e_controller --prefix VController \
	  --Mdir $(@D) $(PARAMS) $(HBM_RTL)
	$(MAKE) -C $(@D) -f VController.mk OBJCACHE= VController__ALL.a verilated.o verilated_threads.o

obj/hbm_rtl: obj/default/check.o $(HBM_MODEL) obj/default/VController__ALL.a
	$(CXX) $(FLAGS) $^ obj/default/verilated.o obj/default/verilated_threads.o $(LDFLAGS) -o $@

obj/hbm_small_rtl: obj/short/check.o $(HBM_MODEL) obj/short/VController__ALL.a
	$(CXX) $(FLAGS) $^ obj/short/verilated.o obj/short/verilated_threads.o $(LDFLAGS) -o $@

obj/short/check.o: HOST_MODE := -DSHORT_TIMING
obj/default/check.o obj/short/check.o: obj/%/check.o: $(TEST)/hbm/rtl.cpp obj/%/VController__ALL.a
	$(CXX) $(FLAGS) $(VTFLAGS) $(HOST_MODE) -I$(@D) -MMD -MP -c $< -o $@

clean:
	rm -rf obj

-include $(wildcard obj/common/*.d obj/hbm/*.d obj/tests/*/*.d obj/*/check.d)
