# SPDX-License-Identifier: Apache-2.0
# Standalone modeled DXA simulator; never called by the default sim build.
ROOT_DIR := ../..
include $(ROOT_DIR)/config.mk

SIM_SRC := $(VORTEX_HOME)/sim/common/dxa_guarded
RTL_ROOT := $(VORTEX_HOME)/hw/rtl
BUILD_HW := $(abspath $(ROOT_DIR)/hw)
DXA_GUARDED_WIDE ?= 0
ifeq ($(DXA_GUARDED_WIDE),1)
STATE := $(CURDIR)/.dxa-guarded-sim-wide
EXE := dxa-guarded-sim-wide
DXA_WIDE_HDL := "-GWIDE_LMEM_WINDOW=1'b1"
DXA_WIDE_CPP := -DVX_DXA_WIDE_LMEM_WINDOW
else ifeq ($(DXA_GUARDED_WIDE),0)
STATE := $(CURDIR)/.dxa-guarded-sim
EXE := dxa-guarded-sim
else
$(error DXA_GUARDED_WIDE must be 0 or 1)
endif
MODEL_DIR := $(STATE)/obj
MODEL := VVX_dxa_guarded_sim_top
RUNTIME_IMAGE := $(STATE)/runtime-image
RUNTIME_SRC := $(VORTEX_HOME)/sw/runtime
HOST_INCLUDE := $(RUNTIME_IMAGE)/include
LIB_NAMES := dxa-transport-client dxa-guarded-batch dxa-le128
HOST_ARCHIVES := $(foreach n,$(LIB_NAMES),$(RUNTIME_IMAGE)/lib/libvortex-$(n).a)
PARTS := dxa_guarded_sim_runner dxa_guarded_sim_main dxa_hbm_phy_media dxa_guarded_completion_store
OBJS := $(addprefix $(STATE)/,$(addsuffix .o,$(PARTS)))
RTL_SPEC := $(SIM_SRC)/rtl_sources.list
RTL_FILES := $(addprefix $(VORTEX_HOME)/,$(shell cat "$(RTL_SPEC)"))
FRONTEND_CONFIG := $(BUILD_HW)/VX_config.vh $(BUILD_HW)/VX_types.vh $(VORTEX_HOME)/hw/unittest/verilator.vlt.in
FRONTEND_INCLUDES := $(BUILD_HW) $(RTL_ROOT) $(RTL_ROOT)/mem $(RTL_ROOT)/libs $(RTL_ROOT)/cp
W16_VERILATOR ?= verilator
VLT := $(shell command -v "$(W16_VERILATOR)" 2>/dev/null | xargs -r realpath)
VLT_INC := $(abspath $(dir $(VLT))/../share/verilator/include)
STRICT_CXXFLAGS := -std=c++17 -O2 -Wall -Wextra -Wconversion -Wsign-conversion -Werror -pedantic-errors

.PHONY: all p170-profile clean
.DELETE_ON_ERROR:
all: $(EXE)

p170-profile:
	@test "$(PROFILE)" = "aigpu-b2-tile" && test "$(XLEN)" = 64
	@test "$(abspath $(ROOT_DIR))" != "$(VORTEX_HOME)"
	@test -x "$(VLT)" && test -f "$(VLT_INC)/verilated.h"

$(STATE) $(MODEL_DIR):
	mkdir -p "$@"

$(STATE)/runtime-ready: $(RUNTIME_SRC)/Makefile   $(RUNTIME_SRC)/common/dxa_transport_client.cpp $(RUNTIME_SRC)/common/dxa_guarded_batch.cpp $(RUNTIME_SRC)/common/dxa_le128.cpp   $(RUNTIME_SRC)/include/experimental/dxa_transport_client.h   $(RUNTIME_SRC)/include/experimental/dxa_guarded_batch.h $(RUNTIME_SRC)/include/experimental/dxa_le128.h   $(ROOT_DIR)/config.mk Makefile | p170-profile $(STATE)
	$(MAKE) -C "$(ROOT_DIR)/sw/runtime" -j1 dxa-transport-client-install 		DXA_TRANSPORT_INSTALLDIR="$(RUNTIME_IMAGE)" CXX="$(CXX)" AR="$(AR)" >"$(STATE)/runtime.log" 2>&1 		|| { cat "$(STATE)/runtime.log"; exit 1; }
	@for f in $(HOST_ARCHIVES); do test -s "$$f" || exit 1; done
	touch "$@"

$(MODEL_DIR)/$(MODEL).mk: $(RTL_SPEC) $(RTL_FILES) $(FRONTEND_CONFIG) Makefile | p170-profile $(MODEL_DIR)
	"$(VLT)" --version >"$(STATE)/version.log"
	@grep -Eq '^Verilator 5.050([[:space:]]|$$)' "$(STATE)/version.log"
	"$(VLT)" --cc --output-split 20000 --Mdir "$(MODEL_DIR)" --language 1800-2012 		--assert -Wall -Wno-fatal -DASSERTIONS -DSIMULATION -DNDEBUG -DVX_CFG_XLEN=64 -DVX_CFG_XLEN_64 		$(addprefix -I,$(FRONTEND_INCLUDES)) "$(VORTEX_HOME)/hw/unittest/verilator.vlt.in" 		--top-module VX_dxa_guarded_sim_top $(DXA_WIDE_HDL) $(RTL_FILES) >"$(STATE)/translate.log" 2>&1 		|| { cat "$(STATE)/translate.log"; exit 1; }

$(STATE)/model-ready: $(MODEL_DIR)/$(MODEL).mk $(SIM_SRC)/split_no_pch.mk | $(STATE)
	$(MAKE) -C "$(MODEL_DIR)" -j1 -f "$(MODEL).mk" -f "$(SIM_SRC)/split_no_pch.mk" 		VM_DEFAULT_RULES=0 VM_PARALLEL_BUILDS=1 OBJCACHE= CXX="$(CXX)" LINK="$(CXX)" 		'AR=$(AR) --thin' OPT_FAST=-O0 OPT_SLOW=-O0 "$(MODEL)__ALL.a" libverilated.a 		>"$(STATE)/compile-rtl.log" 2>&1 || { cat "$(STATE)/compile-rtl.log"; exit 1; }
	@test -z "$$(find "$(MODEL_DIR)" -maxdepth 1 \( -name '*.gch' -o -name '*.pch' -o -name '*__ALL.cpp' \) -print -quit)"
	(cd "$(STATE)" && "$(AR)" t "obj/$(MODEL)__ALL.a" >split.members.log && 	 "$(AR)" t obj/libverilated.a >runtime.members.log)
	touch "$@"

$(STATE)/%.o: $(SIM_SRC)/%.cpp $(MODEL_DIR)/$(MODEL).mk $(STATE)/runtime-ready | $(STATE)
	$(CXX) $(STRICT_CXXFLAGS) $(DXA_WIDE_CPP) -I"$(MODEL_DIR)" -I"$(HOST_INCLUDE)" 		-isystem "$(VLT_INC)" -isystem "$(VLT_INC)/vltstd" -MMD -MF "$(@:.o=.d)" -c "$<" -o "$@"

$(EXE): $(OBJS) $(STATE)/model-ready $(STATE)/runtime-ready
	$(CXX) $(OBJS) $(HOST_ARCHIVES) "$(MODEL_DIR)/$(MODEL)__ALL.a" "$(MODEL_DIR)/libverilated.a" 		-pthread -lpthread -latomic -o "$@.tmp"
	mv -- "$@.tmp" "$@"

-include $(OBJS:.o=.d) $(MODEL_DIR)/$(MODEL)__ver.d

clean:
	rm -rf -- "$(STATE)"
	rm -f -- "$(EXE)" "$(EXE).tmp"
