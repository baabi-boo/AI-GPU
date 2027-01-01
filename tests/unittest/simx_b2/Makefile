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
GUARD_CORE := obj/common/access.o obj/common/spans.o obj/guard/guard.o obj/guard/array.o
GUARD_MODEL := $(GUARD_CORE) obj/guard/device.o obj/guard/transfer.o obj/guard/scrub.o \
               obj/guard/patrol.o obj/guard/walker.o $(HBM_MODEL)
GUARD_RTL := $(RTL)/hbm3e/VX_hbm3e_beat_guard.sv
STACK_RTL := $(RTL)/hbm3e/VX_hbm3e_guarded_top.sv $(GUARD_RTL) $(HBM_RTL)
PORT_RTL := $(RTL)/hbm3e/VX_hbm3e_guarded_scrub_port.sv
PATROL_RTL := $(RTL)/hbm3e/VX_hbm3e_guarded_scrub_patrol.sv $(PORT_RTL)
AXI_CORE := obj/common/axi.o obj/axi/bridge.o obj/axi/window.o obj/axi/coordinator.o \
            obj/axi/drain.o obj/axi/pair.o obj/axi/device.o $(GUARD_CORE) $(HBM_MODEL)
AXI_MODEL := obj/axi/program.o obj/axi/runner.o obj/axi/ledger.o obj/axi/trace.o $(AXI_CORE)
AXI_RTL := $(RTL)/hbm3e/VX_hbm3e_axi.sv
CFG_RTL := $(RTL)/hbm3e/VX_hbm3e_axi_window_pair_cfg.sv
WINDOW_RTL := $(RTL)/hbm3e/VX_hbm3e_guarded_window_port.sv
DRAIN_RTL := $(RTL)/hbm3e/VX_hbm3e_axi_guarded_window_drain.sv \
             $(RTL)/hbm3e/VX_hbm3e_axi_guarded.sv $(AXI_RTL) $(WINDOW_RTL)
PAIR_RTL := $(RTL)/hbm3e/VX_hbm3e_axi_window_pair_top.sv $(CFG_RTL) $(DRAIN_RTL) $(STACK_RTL)
HBM_SMALL := -GCHANNELS=1 -GBANKS=4 -GGROUPS=2 -GSLOTS=3 -GTOKEN_GENERATION_BITS=2 \
             -GT_REFI=91 -GAGE_LIMIT=5 -GT_RCD=2 -GT_RAS=5 -GT_RP=3 -GT_FAW=13 \
             -GT_RRD_S=1 -GT_RRD_L=3 -GT_CCD_S=1 -GT_CCD_L=2 -GT_RFC_PB=9

.PHONY: all run rtl-hbm run-hbm run-guard run-axi clean FORCE
all: obj/hbm_replay obj/hbm_native obj/hbm_rtl obj/hbm_small_rtl obj/guard_replay obj/guard_native \
     obj/guard_rtl obj/axi_replay obj/axi_native obj/axi_rtl
run: run-hbm run-guard run-axi run-niu

run-axi: obj/axi_replay obj/axi_native obj/axi_rtl
	python3 $(TEST)/axi/replay.py ./obj/axi_replay
	./obj/axi_native
	./obj/axi_rtl

run-hbm: obj/hbm_replay obj/hbm_native rtl-hbm
	python3 $(TEST)/hbm/replay.py ./obj/hbm_replay
	./obj/hbm_native

run-guard: obj/guard_replay obj/guard_native obj/guard_rtl
	python3 $(TEST)/guard/replay.py ./obj/guard_replay
	./obj/guard_native
	./obj/guard_rtl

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

REPLAY := obj/common/records.o obj/hbm/commands.o
obj/guard_replay: obj/guard/replay.o $(REPLAY) $(GUARD_MODEL)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/hbm_replay: obj/hbm/replay.o $(REPLAY) $(HBM_MODEL)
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

obj/beat/VGuard__ALL.a: NAME := VGuard
obj/beat/VGuard__ALL.a: TOP := VX_hbm3e_beat_guard
obj/beat/VGuard__ALL.a: PARAMS := -GCLIENTS=4 -GDEPTH=5
obj/beat/VGuard__ALL.a: $(GUARD_RTL)
obj/guarded/VGuarded__ALL.a: NAME := VGuarded
obj/guarded/VGuarded__ALL.a: TOP := VX_hbm3e_guarded_top
obj/guarded/VGuarded__ALL.a: $(STACK_RTL)
obj/port/VScrub__ALL.a: NAME := VScrub
obj/port/VScrub__ALL.a: TOP := VX_hbm3e_guarded_scrub_port
obj/port/VScrub__ALL.a: $(PORT_RTL)
obj/patrol/VPatrol__ALL.a: NAME := VPatrol
obj/patrol/VPatrol__ALL.a: TOP := VX_hbm3e_guarded_scrub_patrol
obj/patrol/VPatrol__ALL.a: $(PATROL_RTL)
GUARD_ARCHIVES := obj/beat/VGuard__ALL.a obj/guarded/VGuarded__ALL.a \
                  obj/port/VScrub__ALL.a obj/patrol/VPatrol__ALL.a

obj/bridge/VBridge__ALL.a: NAME := VBridge
obj/bridge/VBridge__ALL.a: TOP := VX_hbm3e_axi
obj/bridge/VBridge__ALL.a: $(AXI_RTL)
obj/cfg/VCfg__ALL.a: NAME := VCfg
obj/cfg/VCfg__ALL.a: TOP := VX_hbm3e_axi_window_pair_cfg
obj/cfg/VCfg__ALL.a: $(CFG_RTL)
obj/window/VWindow__ALL.a: NAME := VWindow
obj/window/VWindow__ALL.a: TOP := VX_hbm3e_guarded_window_port
obj/window/VWindow__ALL.a: $(WINDOW_RTL)
obj/drain/VDrain__ALL.a: NAME := VDrain
obj/drain/VDrain__ALL.a: TOP := VX_hbm3e_axi_guarded_window_drain
obj/drain/VDrain__ALL.a: $(DRAIN_RTL)
obj/pair/VPair__ALL.a: NAME := VPair
obj/pair/VPair__ALL.a: TOP := VX_hbm3e_axi_window_pair_top
obj/pair/VPair__ALL.a: $(PAIR_RTL)
AXI_ARCHIVES := obj/bridge/VBridge__ALL.a obj/cfg/VCfg__ALL.a obj/window/VWindow__ALL.a \
                obj/drain/VDrain__ALL.a obj/pair/VPair__ALL.a

NOC_PACKAGES := $(RTL)/noc/VX_noc_pkg.sv $(RTL)/coherence/VX_l2_moesi_pkg.sv \
                $(RTL)/ucie/VX_ucie_pkg.sv $(RTL)/ucie/VX_p2_coh_bridge_pkg.sv
NOC_HEADERS := $(RTL)/VX_platform.vh $(RTL)/VX_scope.vh
NOC_LIBS := $(addprefix $(RTL)/libs/VX_,fifo_queue.sv pending_size.sv dp_ram.sv \
            onehot_mux.sv find_first.sv)
NOC_FABRIC := $(RTL)/noc/fabric/VX_noc
NOC_VFLAGS := -DSIMULATION -I$(RTL) -I$(ROOT_DIR)/hw -y $(RTL)/libs
NIU_ARGS := -GMESH_X=3 -GMESH_Y=2 -GNODE_ID=4
NIU_ARCHIVES := obj/enc/VEnc__ALL.a obj/dec/VDec__ALL.a obj/coh/VCoh__ALL.a \
                obj/tx/VTx__ALL.a obj/rx/VRx__ALL.a obj/pipe/VPipe__ALL.a

$(NIU_ARCHIVES): EXTRA_VFLAGS := $(NOC_VFLAGS)
$(NIU_ARCHIVES): $(NOC_PACKAGES) $(NOC_HEADERS)

obj/enc/VEnc__ALL.a: NAME := VEnc
obj/enc/VEnc__ALL.a: TOP := VX_noc_flit_ecc_enc
obj/enc/VEnc__ALL.a: $(NOC_FABRIC)_flit_ecc_enc.sv
obj/dec/VDec__ALL.a: NAME := VDec
obj/dec/VDec__ALL.a: TOP := VX_noc_flit_ecc_dec
obj/dec/VDec__ALL.a: $(NOC_FABRIC)_flit_ecc_dec.sv
obj/coh/VCoh__ALL.a obj/tx/VTx__ALL.a obj/rx/VRx__ALL.a: PARAMS := $(NIU_ARGS)
obj/coh/VCoh__ALL.a obj/tx/VTx__ALL.a obj/rx/VRx__ALL.a: $(NOC_FABRIC)_coh_bridge.sv
obj/coh/VCoh__ALL.a: NAME := VCoh
obj/coh/VCoh__ALL.a: TOP := VX_noc_coh_bridge
obj/tx/VTx__ALL.a: NAME := VTx
obj/tx/VTx__ALL.a: TOP := VX_noc_niu_tx
obj/tx/VTx__ALL.a: $(NOC_FABRIC)_niu_tx.sv $(NOC_FABRIC)_flit_ecc_enc.sv $(NOC_LIBS)
obj/rx/VRx__ALL.a: NAME := VRx
obj/rx/VRx__ALL.a: TOP := VX_noc_niu_rx
obj/rx/VRx__ALL.a: $(NOC_FABRIC)_niu_rx.sv $(NOC_FABRIC)_flit_ecc_dec.sv $(NOC_LIBS)
obj/pipe/VPipe__ALL.a: NAME := VPipe
obj/pipe/VPipe__ALL.a: TOP := VX_noc_link_pipe
obj/pipe/VPipe__ALL.a: $(NOC_FABRIC)_link_pipe.sv

NOC_ROUTER := $(RTL)/noc/router/VX_noc
ROUTER_SITE := -GMESH_X=3 -GMESH_Y=2 -GROUTER_X=1 -GROUTER_Y=1
INTAKE_ARCHIVES := obj/buf/VBuf__ALL.a obj/route/VRoute__ALL.a obj/west/VWest__ALL.a \
                   obj/state/VState__ALL.a obj/credit/VCredits__ALL.a obj/escape/VEscape__ALL.a
$(INTAKE_ARCHIVES): EXTRA_VFLAGS := $(NOC_VFLAGS)
$(INTAKE_ARCHIVES): $(NOC_PACKAGES) $(NOC_HEADERS)

obj/buf/VBuf__ALL.a: NAME := VBuf
obj/buf/VBuf__ALL.a: TOP := VX_noc_input_vc_buf
obj/buf/VBuf__ALL.a: PARAMS := -GVC_DEPTH=8 -GPORT_ID=4
obj/buf/VBuf__ALL.a: $(NOC_ROUTER)_input_vc_buf.sv
obj/route/VRoute__ALL.a obj/west/VWest__ALL.a: TOP := VX_noc_route_comp
obj/route/VRoute__ALL.a obj/west/VWest__ALL.a: $(NOC_ROUTER)_route_comp.sv
obj/route/VRoute__ALL.a: NAME := VRoute
obj/route/VRoute__ALL.a: PARAMS := $(ROUTER_SITE) -GPORT_ID=4
obj/west/VWest__ALL.a: NAME := VWest
obj/west/VWest__ALL.a: PARAMS := $(ROUTER_SITE) -GPORT_ID=3
obj/state/VState__ALL.a: NAME := VState
obj/state/VState__ALL.a: TOP := VX_noc_vc_state
obj/state/VState__ALL.a: PARAMS := -GPORT_ID=4
obj/state/VState__ALL.a: $(NOC_ROUTER)_vc_state.sv
obj/credit/VCredits__ALL.a: NAME := VCredits
obj/credit/VCredits__ALL.a: TOP := VX_noc_credit_ctrl
obj/credit/VCredits__ALL.a: PARAMS := -GVC_DEPTH=8
obj/credit/VCredits__ALL.a: $(NOC_ROUTER)_credit_ctrl.sv
obj/escape/VEscape__ALL.a: NAME := VEscape
obj/escape/VEscape__ALL.a: TOP := VX_noc_escape_vc_ctrl
obj/escape/VEscape__ALL.a: $(NOC_ROUTER)_escape_vc_ctrl.sv

CROSS_ARCHIVES := obj/router_top/VRouter__ALL.a obj/qos/VQos__ALL.a obj/allocate/VAllocate__ALL.a \
                  obj/switch/VSwitch__ALL.a obj/fork/VFork__ALL.a obj/crossbar/VCrossbar__ALL.a \
                  obj/latch/VLatch__ALL.a
$(CROSS_ARCHIVES): EXTRA_VFLAGS := $(NOC_VFLAGS)
$(CROSS_ARCHIVES): $(NOC_PACKAGES) $(NOC_HEADERS)
ROUTER_RTL := $(addprefix $(NOC_ROUTER)_,credit_ctrl.sv escape_vc_ctrl.sv flit_latch.sv \
              input_vc_buf.sv mcast_fork.sv qos_arbiter.sv route_comp.sv router_telemetry.sv \
              sw_alloc.sv vc_alloc.sv vc_state.sv xbar.sv router_top.sv)

obj/router_top/VRouter__ALL.a: NAME := VRouter
obj/router_top/VRouter__ALL.a: TOP := VX_noc_router_top
obj/router_top/VRouter__ALL.a: PARAMS := $(ROUTER_SITE) -GVC_DEPTH=8
obj/router_top/VRouter__ALL.a: $(ROUTER_RTL)
obj/qos/VQos__ALL.a: NAME := VQos
obj/qos/VQos__ALL.a: TOP := VX_noc_qos_arbiter
obj/qos/VQos__ALL.a: $(NOC_ROUTER)_qos_arbiter.sv
obj/allocate/VAllocate__ALL.a: NAME := VAllocate
obj/allocate/VAllocate__ALL.a: TOP := VX_noc_vc_alloc
obj/allocate/VAllocate__ALL.a: $(NOC_ROUTER)_vc_alloc.sv
obj/switch/VSwitch__ALL.a: NAME := VSwitch
obj/switch/VSwitch__ALL.a: TOP := VX_noc_sw_alloc
obj/switch/VSwitch__ALL.a: $(NOC_ROUTER)_qos_arbiter.sv $(NOC_ROUTER)_sw_alloc.sv
obj/fork/VFork__ALL.a: NAME := VFork
obj/fork/VFork__ALL.a: TOP := VX_noc_mcast_fork
obj/fork/VFork__ALL.a: PARAMS := $(ROUTER_SITE)
obj/fork/VFork__ALL.a: $(NOC_ROUTER)_mcast_fork.sv
obj/crossbar/VCrossbar__ALL.a: NAME := VCrossbar
obj/crossbar/VCrossbar__ALL.a: TOP := VX_noc_xbar
obj/crossbar/VCrossbar__ALL.a: PARAMS := -GMESH_X=3
obj/crossbar/VCrossbar__ALL.a: $(NOC_ROUTER)_xbar.sv
obj/latch/VLatch__ALL.a: NAME := VLatch
obj/latch/VLatch__ALL.a: TOP := VX_noc_flit_latch
obj/latch/VLatch__ALL.a: $(NOC_ROUTER)_flit_latch.sv

NOC_CONTROL := $(RTL)/noc/qos_coll/VX_noc
MONITOR_ARCHIVES := obj/watch/VWatch__ALL.a obj/metric/VMetric__ALL.a obj/age/VAge__ALL.a \
                    obj/advisor/VAdvisor__ALL.a obj/congestion/VCongestion__ALL.a \
                    obj/shaper/VShaper__ALL.a obj/capture/VCapture__ALL.a
$(MONITOR_ARCHIVES): EXTRA_VFLAGS := $(NOC_VFLAGS)
$(MONITOR_ARCHIVES): $(NOC_PACKAGES) $(NOC_HEADERS)
obj/watch/VWatch__ALL.a: NAME := VWatch
obj/watch/VWatch__ALL.a: TOP := VX_noc_deadlock_wdt
obj/watch/VWatch__ALL.a: $(NOC_FABRIC)_deadlock_wdt.sv
obj/metric/VMetric__ALL.a: NAME := VMetric
obj/metric/VMetric__ALL.a: TOP := VX_noc_perf_mon
obj/metric/VMetric__ALL.a: $(NOC_FABRIC)_perf_mon.sv
obj/age/VAge__ALL.a: NAME := VAge
obj/age/VAge__ALL.a: TOP := VX_noc_age_matrix
obj/age/VAge__ALL.a: PARAMS := -GNUM_REQS=25
obj/age/VAge__ALL.a: $(NOC_CONTROL)_age_matrix.sv
obj/advisor/VAdvisor__ALL.a: NAME := VAdvisor
obj/advisor/VAdvisor__ALL.a: TOP := VX_noc_adaptive_advisor
obj/advisor/VAdvisor__ALL.a: PARAMS := -GMESH_X=2 -GMESH_Y=2 -GVC_DEPTH=8
obj/advisor/VAdvisor__ALL.a: $(NOC_CONTROL)_adaptive_advisor.sv
obj/congestion/VCongestion__ALL.a: NAME := VCongestion
obj/congestion/VCongestion__ALL.a: TOP := VX_noc_congestion_ctrl
obj/congestion/VCongestion__ALL.a: PARAMS := -GNUM_NODES=4
obj/congestion/VCongestion__ALL.a: $(NOC_CONTROL)_congestion_ctrl.sv
obj/shaper/VShaper__ALL.a: NAME := VShaper
obj/shaper/VShaper__ALL.a: TOP := VX_noc_token_bucket
obj/shaper/VShaper__ALL.a: PARAMS := -GNUM_NODES=4
obj/shaper/VShaper__ALL.a: $(NOC_CONTROL)_token_bucket.sv
obj/capture/VCapture__ALL.a: NAME := VCapture
obj/capture/VCapture__ALL.a: TOP := VX_noc_trace_capture
obj/capture/VCapture__ALL.a: PARAMS := -GMESH_X=2 -GMESH_Y=2
obj/capture/VCapture__ALL.a: $(NOC_CONTROL)_trace_capture.sv

EXTENSION_ARCHIVES := obj/reorder/VReorder__ALL.a obj/tree/VTree__ALL.a obj/extension/VExtension__ALL.a
$(EXTENSION_ARCHIVES): EXTRA_VFLAGS := $(NOC_VFLAGS)
$(EXTENSION_ARCHIVES): $(NOC_PACKAGES) $(NOC_HEADERS)
CONTROL_RTL := $(addprefix $(NOC_CONTROL)_,age_matrix.sv adaptive_advisor.sv congestion_ctrl.sv \
               token_bucket.sv trace_capture.sv pkt_rob.sv coll_tree_engine.sv adv_fabric_ext.sv)

obj/reorder/VReorder__ALL.a: NAME := VReorder
obj/reorder/VReorder__ALL.a: TOP := VX_noc_pkt_rob
obj/reorder/VReorder__ALL.a: PARAMS := -GMESH_X=2 -GMESH_Y=2 -GNUM_NODES=4
obj/reorder/VReorder__ALL.a: $(NOC_CONTROL)_pkt_rob.sv
obj/tree/VTree__ALL.a: NAME := VTree
obj/tree/VTree__ALL.a: TOP := VX_noc_coll_tree_engine
obj/tree/VTree__ALL.a: PARAMS := -GMESH_X=2 -GMESH_Y=2
obj/tree/VTree__ALL.a: $(NOC_CONTROL)_coll_tree_engine.sv
obj/extension/VExtension__ALL.a: NAME := VExtension
obj/extension/VExtension__ALL.a: TOP := VX_noc_adv_fabric_ext
obj/extension/VExtension__ALL.a: PARAMS := -GMESH_X=2 -GMESH_Y=2 -GVC_DEPTH=8
obj/extension/VExtension__ALL.a: $(CONTROL_RTL)

include $(TEST)/tmem/models.mk

B2_ARCHIVES := $(GUARD_ARCHIVES) $(AXI_ARCHIVES) $(NIU_ARCHIVES) $(INTAKE_ARCHIVES) \
               $(CROSS_ARCHIVES) $(MONITOR_ARCHIVES) $(EXTENSION_ARCHIVES) $(TMEM_ARCHIVES)
$(B2_ARCHIVES): Makefile obj/flags
	@mkdir -p $(@D)
	$(VERILATOR) --cc --assert -DASSERTIONS $(EXTRA_VFLAGS) --top-module $(TOP) --prefix $(NAME) \
	  --Mdir $(@D) $(PARAMS) $(filter %.sv,$^)
	$(MAKE) -C $(@D) -f $(NAME).mk OBJCACHE= $(NAME)__ALL.a

obj/beat/verilated.o obj/beat/verilated_threads.o: obj/beat/VGuard__ALL.a
	$(MAKE) -C $(@D) -f VGuard.mk OBJCACHE= $(@F)

GUARD_CHECK := obj/tests/guard/rtl.o obj/tests/guard/maintenance.o
GUARD_INCLUDES := $(foreach d,beat guarded port patrol,-isystem obj/$(d))
$(GUARD_CHECK): obj/tests/guard/%.o: $(TEST)/guard/%.cpp $(GUARD_ARCHIVES) obj/flags
	@mkdir -p $(@D)
	$(CXX) $(FLAGS) $(VTFLAGS) $(GUARD_INCLUDES) -MMD -MP -c $< -o $@

obj/guard_rtl: $(GUARD_CHECK) $(GUARD_MODEL) $(GUARD_ARCHIVES) obj/beat/verilated.o obj/beat/verilated_threads.o
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/guard_native: obj/tests/guard/native.o $(GUARD_MODEL)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/pair/verilated.o obj/pair/verilated_threads.o: obj/pair/VPair__ALL.a
	$(MAKE) -C $(@D) -f VPair.mk OBJCACHE= $(@F)

AXI_CHECK := obj/tests/axi/rtl.o obj/tests/axi/management.o obj/tests/axi/system.o
AXI_INCLUDES := $(foreach d,bridge cfg window drain pair,-isystem obj/$(d))
$(AXI_CHECK): obj/tests/axi/%.o: $(TEST)/axi/%.cpp $(AXI_ARCHIVES) obj/flags
	@mkdir -p $(@D)
	$(CXX) $(FLAGS) $(VTFLAGS) $(AXI_INCLUDES) -MMD -MP -c $< -o $@

obj/axi_replay: obj/axi/replay.o $(REPLAY) $(AXI_MODEL)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/axi_rtl: $(AXI_CHECK) $(AXI_MODEL) $(AXI_ARCHIVES) obj/pair/verilated.o obj/pair/verilated_threads.o
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/axi_native: obj/tests/axi/native.o $(AXI_MODEL)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

NOC_RECORDS := obj/common/noc/flit.o obj/common/noc/coherence.o obj/common/noc/protection.o \
               obj/common/noc/payload.o
NIU_MODEL := $(NOC_RECORDS) obj/noc/bridge.o obj/noc/transmitter.o obj/noc/receiver.o \
             obj/noc/device.o obj/noc/traffic.o
NIU_CHECK := obj/tests/noc/protection.o obj/tests/noc/bridge.o obj/tests/noc/niu.o
NIU_INCLUDES := $(foreach d,enc dec coh tx rx pipe,-isystem obj/$(d))

obj/enc/verilated.o obj/enc/verilated_threads.o: obj/enc/VEnc__ALL.a
	$(MAKE) -C $(@D) -f VEnc.mk OBJCACHE= $(@F)

$(NIU_CHECK): obj/tests/noc/%.o: $(TEST)/noc/%.cpp $(NIU_ARCHIVES) obj/flags
	@mkdir -p $(@D)
	$(CXX) $(FLAGS) $(VTFLAGS) $(NIU_INCLUDES) -MMD -MP -c $< -o $@

obj/niu_rtl: $(NIU_CHECK) $(NIU_MODEL) $(NIU_ARCHIVES) obj/enc/verilated.o obj/enc/verilated_threads.o
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/niu_native: obj/tests/noc/native.o $(NIU_MODEL)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

.PHONY: run-niu
all: obj/niu_native obj/niu_rtl
run-niu: obj/niu_native obj/niu_rtl
	./obj/niu_native
	./obj/niu_rtl

ROUTER_RECORDS := obj/common/router/routing.o obj/common/router/path.o obj/common/router/budget.o
INTAKE_MODEL := $(NOC_RECORDS) $(ROUTER_RECORDS) obj/router/ingress.o obj/router/circuits.o \
                obj/router/credits.o obj/router/intake.o
INTAKE_CHECK := obj/tests/router/inputs.o obj/tests/router/feedback.o obj/tests/router/pipeline.o
INTAKE_INCLUDES := $(foreach d,buf route west state credit escape,-isystem obj/$(d))

obj/buf/verilated.o obj/buf/verilated_threads.o: obj/buf/VBuf__ALL.a
	$(MAKE) -C $(@D) -f VBuf.mk OBJCACHE= $(@F)

$(INTAKE_CHECK): obj/tests/router/%.o: $(TEST)/router/%.cpp $(INTAKE_ARCHIVES) obj/flags
	@mkdir -p $(@D)
	$(CXX) $(FLAGS) $(VTFLAGS) $(INTAKE_INCLUDES) -MMD -MP -c $< -o $@

obj/intake_rtl: $(INTAKE_CHECK) $(INTAKE_MODEL) $(INTAKE_ARCHIVES) obj/buf/verilated.o obj/buf/verilated_threads.o
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/intake_native: obj/tests/router/intake.o $(INTAKE_MODEL)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

.PHONY: run-intake
all: obj/intake_native obj/intake_rtl
run: run-intake
run-intake: obj/intake_native obj/intake_rtl
	./obj/intake_native
	./obj/intake_rtl

ROUTER_MODEL := $(INTAKE_MODEL) obj/common/router/counters.o obj/router/allocation.o \
                obj/router/arbitration.o obj/router/crossbar.o obj/router/multicast.o \
                obj/router/router.o obj/router/experiment.o
CROSS_CHECK := obj/tests/router/decisions.o obj/tests/router/replication.o obj/tests/router/top.o
CROSS_INCLUDES := $(foreach d,router_top qos allocate switch fork crossbar latch,-isystem obj/$(d))

obj/router_top/verilated.o obj/router_top/verilated_threads.o: obj/router_top/VRouter__ALL.a
	$(MAKE) -C $(@D) -f VRouter.mk OBJCACHE= $(@F)

$(CROSS_CHECK): obj/tests/router/%.o: $(TEST)/router/%.cpp $(CROSS_ARCHIVES) obj/flags
	@mkdir -p $(@D)
	$(CXX) $(FLAGS) $(VTFLAGS) $(CROSS_INCLUDES) -MMD -MP -c $< -o $@

obj/router_rtl: $(CROSS_CHECK) $(ROUTER_MODEL) $(CROSS_ARCHIVES) \
                obj/router_top/verilated.o obj/router_top/verilated_threads.o
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/router_native: obj/tests/router/native.o $(ROUTER_MODEL)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/router_replay: obj/router/replay.o obj/common/records.o $(ROUTER_MODEL)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

.PHONY: run-router
all: obj/router_native obj/router_rtl obj/router_replay
run: run-router
run-router: obj/router_native obj/router_rtl obj/router_replay
	./obj/router_native
	./obj/router_rtl
	python3 $(TEST)/router/replay.py ./obj/router_replay

MONITOR_MODEL := obj/common/monitor/sample.o obj/monitor/watch.o obj/monitor/age.o \
                 obj/monitor/advisor.o obj/monitor/congestion.o obj/monitor/shaper.o \
                 obj/monitor/capture.o obj/common/router/counters.o obj/common/router/routing.o \
                 obj/common/noc/flit.o obj/common/noc/protection.o
MONITOR_CHECK := obj/tests/monitor/watch.o obj/tests/monitor/decision.o obj/tests/monitor/pressure.o \
                 obj/tests/monitor/capture.o
MONITOR_INCLUDES := $(foreach d,watch metric age advisor congestion shaper capture,-isystem obj/$(d))

obj/watch/verilated.o obj/watch/verilated_threads.o: obj/watch/VWatch__ALL.a
	$(MAKE) -C $(@D) -f VWatch.mk OBJCACHE= $(@F)

$(MONITOR_CHECK): obj/tests/monitor/%.o: $(TEST)/monitor/%.cpp $(MONITOR_ARCHIVES) obj/flags
	@mkdir -p $(@D)
	$(CXX) $(FLAGS) $(VTFLAGS) $(MONITOR_INCLUDES) -MMD -MP -c $< -o $@

obj/monitor_rtl: $(MONITOR_CHECK) $(MONITOR_MODEL) $(MONITOR_ARCHIVES) \
                 obj/watch/verilated.o obj/watch/verilated_threads.o
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/monitor_native: obj/tests/monitor/native.o $(MONITOR_MODEL)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

.PHONY: run-monitor
all: obj/monitor_native obj/monitor_rtl
run: run-monitor
run-monitor: obj/monitor_native obj/monitor_rtl
	./obj/monitor_native
	./obj/monitor_rtl

COLLECTIVE_MODEL := $(MONITOR_MODEL) obj/common/collective/reduction.o obj/collective/reorder.o \
                    obj/collective/engine.o obj/collective/extension.o obj/collective/network.o \
                    obj/collective/run.o
COLLECTIVE_CHECK := obj/tests/collective/reorder.o obj/tests/collective/engine.o \
                    obj/tests/collective/extension.o
COLLECTIVE_INCLUDES := $(foreach d,reorder tree extension,-isystem obj/$(d))

obj/tree/verilated.o obj/tree/verilated_threads.o: obj/tree/VTree__ALL.a
	$(MAKE) -C $(@D) -f VTree.mk OBJCACHE= $(@F)

$(COLLECTIVE_CHECK): obj/tests/collective/%.o: $(TEST)/collective/%.cpp $(EXTENSION_ARCHIVES) obj/flags
	@mkdir -p $(@D)
	$(CXX) $(FLAGS) $(VTFLAGS) $(COLLECTIVE_INCLUDES) -MMD -MP -c $< -o $@

obj/collective_rtl: $(COLLECTIVE_CHECK) $(COLLECTIVE_MODEL) $(EXTENSION_ARCHIVES) \
                    obj/tree/verilated.o obj/tree/verilated_threads.o
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/collective_native: obj/tests/collective/native.o $(COLLECTIVE_MODEL)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/collective_replay: obj/collective/replay.o obj/common/records.o $(COLLECTIVE_MODEL)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

.PHONY: run-collective
all: obj/collective_native obj/collective_rtl obj/collective_replay
run: run-collective
run-collective: obj/collective_native obj/collective_rtl obj/collective_replay
	./obj/collective_native
	./obj/collective_rtl
	python3 $(TEST)/collective/replay.py ./obj/collective_replay

clean:
	rm -rf obj

-include $(wildcard obj/common/*.d obj/common/noc/*.d obj/tests/*/*.d obj/*/check.d)
-include $(wildcard obj/hbm/*.d obj/guard/*.d obj/axi/*.d obj/noc/*.d)
-include $(wildcard obj/common/router/*.d obj/router/*.d)
-include $(wildcard obj/common/monitor/*.d obj/monitor/*.d)
-include $(wildcard obj/common/collective/*.d obj/collective/*.d)
