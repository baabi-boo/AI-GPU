# SPDX-License-Identifier: Apache-2.0
TMEM_BANKS := $(TMEM_DIR)/banks
TMEM_ENC := obj/tmenc/VTEncoder__ALL.a obj/tmencreg/VTEncoderReg__ALL.a
TMEM_DEC := obj/tmdec/VTDecoder__ALL.a obj/tmdecreg/VTDecoderReg__ALL.a
TMEM_SRAM := obj/tmsram/VTSram__ALL.a
TMEM_STORAGE := $(TMEM_ENC) $(TMEM_DEC) $(TMEM_SRAM)
TMEM_ARCHIVES += $(TMEM_STORAGE)

$(TMEM_STORAGE): EXTRA_VFLAGS := $(NOC_VFLAGS)
$(TMEM_STORAGE): $(TMEM_RTL) $(RTL)/VX_platform.vh $(RTL)/VX_scope.vh $(TEST)/tmem/storage.mk
$(TMEM_ENC): TOP := VX_tmem_ecc_enc
$(TMEM_ENC): $(TMEM_BANKS)/VX_tmem_ecc_enc.sv
$(TMEM_DEC): TOP := VX_tmem_ecc_dec
$(TMEM_DEC): $(TMEM_BANKS)/VX_tmem_ecc_dec.sv
$(firstword $(TMEM_ENC)): NAME := VTEncoder
$(lastword $(TMEM_ENC)): NAME := VTEncoderReg
$(firstword $(TMEM_DEC)): NAME := VTDecoder
$(lastword $(TMEM_DEC)): NAME := VTDecoderReg
$(lastword $(TMEM_ENC)) $(lastword $(TMEM_DEC)): PARAMS := -GPIPE_STAGES=1

$(TMEM_SRAM): NAME := VTSram
$(TMEM_SRAM): TOP := VX_tmem_sram_bank
$(TMEM_SRAM): $(TMEM_BANKS)/VX_tmem_sram_bank.sv $(RTL)/libs/VX_dp_ram.sv \
              $(TMEM_BANKS)/VX_tmem_ecc_enc.sv $(TMEM_BANKS)/VX_tmem_ecc_dec.sv

TMEM_MEMORY := obj/common/tmem/location.o obj/common/tmem/hsiao.o obj/tmem/bank.o obj/tmem/checked.o
TMEM_STORAGE_INC := $(foreach dir,$(dir $(TMEM_STORAGE)),-isystem $(dir))
obj/tests/tmem/storage_rtl.o: $(TEST)/tmem/storage_rtl.cpp $(TMEM_STORAGE) obj/flags
	@mkdir -p $(@D)
	$(CXX) $(FLAGS) $(VTFLAGS) $(TMEM_STORAGE_INC) -MMD -MP -c $< -o $@

obj/tmem_storage_rtl: obj/tests/tmem/storage_rtl.o $(TMEM_MEMORY) $(TMEM_STORAGE) $(TMEM_RT)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

obj/tmem_storage: obj/tests/tmem/storage.o $(TMEM_MEMORY)
	$(CXX) $(FLAGS) $^ $(LDFLAGS) -o $@

.PHONY: run-tmem-storage
all: obj/tmem_storage obj/tmem_storage_rtl
run-tmem: run-tmem-storage
run-tmem-storage: obj/tmem_storage obj/tmem_storage_rtl
	./obj/tmem_storage
	./obj/tmem_storage_rtl
