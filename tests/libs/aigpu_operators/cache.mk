# SPDX-License-Identifier: Apache-2.0
# Opt-in object reuse for the combined operator image. Paths retain the
# library hierarchy because several host sources share a basename.
HOST_CACHE := obj/host$(PROJECT_SUFFIX)
DEVICE_CACHE := obj/rv$(XLEN)
HOST_OBJECTS := $(patsubst $(LIB_ROOT)/%.cpp,$(HOST_CACHE)/%.o,$(NATIVE_SRCS))
DEVICE_SOURCE := $(PACKED)/packed_device.cpp
DEVICE_INPUTS := $(filter-out $(DEVICE_SOURCE),$(VX_SRCS))
DEVICE_OBJECTS := $(patsubst $(LIB_ROOT)/%.cpp,$(DEVICE_CACHE)/%.o,$(DEVICE_INPUTS))
CACHE_STAMPS := $(HOST_CACHE)/flags $(HOST_CACHE)/exports $(DEVICE_CACHE)/flags
CACHE_DEPS := $(HOST_OBJECTS:.o=.d) $(DEVICE_OBJECTS:.o=.d) \
              $(DEVICE_CACHE)/packed_device.d $(DEVICE_CACHE)/startup.d
CACHE_RULES := $(SRC_DIR)/cache.mk
CACHE_MODE := obj/operator-layout

# The two layouts use different object paths for the common final link.
# Recreate its startup object when changing layouts, even if the final
# ELF was removed and the original source files are unchanged.
$(CACHE_MODE): FORCE
	@mkdir -p $(dir $@)
	@set -eu; tmp=$@.tmp.$$$$; \
	 printf '%s\n' '$(if $(filter 1,$(OPERATOR_CACHE)),cached,direct)' > "$$tmp"; \
	 if cmp -s "$$tmp" $@; then rm -f "$$tmp"; else mv -f "$$tmp" $@; fi

vx_start.o $(NATIVE): $(CACHE_MODE)
vx_start.o: $(VORTEX_HOME)/sw/kernel/scripts/link$(XLEN).ld
kernel.vxbin: $(VORTEX_HOME)/sw/kernel/scripts/vxbin.py

.PHONY: clean-operator-cache
clean-operators: clean-operator-cache
clean-operator-cache:
	rm -f $(HOST_OBJECTS) $(DEVICE_OBJECTS) $(CACHE_DEPS) $(CACHE_STAMPS) $(CACHE_MODE)

ifeq ($(OPERATOR_CACHE),1)
# Hold the selected command, flags, target and compiler version alongside
# the compiler-generated header dependencies. Only the C ABI translation
# unit depends on the set of exported operator families.
HOST_BASE_FLAGS := $(filter-out -DAIGPU_FLASH_ENABLE_%,$(NATIVE_FLAGS))

$(HOST_CACHE)/flags: private CACHE_FLAGS := $(CXX) $(CXXFLAGS) $(HOST_BASE_FLAGS)
$(HOST_CACHE)/exports: private CACHE_FLAGS := $(NATIVE_FLAGS) $(LDFLAGS)
$(HOST_CACHE)/flags $(HOST_CACHE)/exports: private CACHE_COMPILER := $(CXX)
$(DEVICE_CACHE)/flags: private CACHE_FLAGS := $(VX_CXX) $(VX_CFLAGS) $(VX_LDFLAGS) $(VX_KMU_FLAG)
$(DEVICE_CACHE)/flags: private CACHE_COMPILER := $(VX_CXX)
$(CACHE_STAMPS): FORCE
	@mkdir -p $(dir $@)
	@set -eu; tmp=$@.tmp.$$$$; \
	 { printf '%s\n' '$(VORTEX_HOME)' '$(CACHE_FLAGS)'; \
	   $(CACHE_COMPILER) --version; $(CACHE_COMPILER) -dumpmachine; } > "$$tmp"; \
	 if cmp -s "$$tmp" $@; then rm -f "$$tmp"; else mv -f "$$tmp" $@; fi

$(HOST_CACHE)/aigpu_flash/native.o: private HOST_BASE_FLAGS := $(NATIVE_FLAGS)
$(HOST_CACHE)/aigpu_flash/native.o: $(HOST_CACHE)/exports
$(HOST_CACHE)/%.o: $(LIB_ROOT)/%.cpp $(HOST_CACHE)/flags $(CACHE_RULES)
	@mkdir -p $(dir $@)
	$(CXX) $(CXXFLAGS) $(HOST_BASE_FLAGS) -MD -MP -MF $(@:.o=.d) -c $< -o $@

$(NATIVE): $(HOST_OBJECTS) $(RT_LIB_DIR)/libvortex.so $(CONFIG_STAMP)
	$(CXX) $(CXXFLAGS) $(NATIVE_FLAGS) -shared -Wl,--no-undefined $(HOST_OBJECTS) $(LDFLAGS) -o $@

$(DEVICE_CACHE)/%.o: $(LIB_ROOT)/%.cpp $(DEVICE_CACHE)/flags $(CACHE_RULES)
	@mkdir -p $(dir $@)
	$(VX_CXX) $(VX_CFLAGS) -MD -MP -MF $(@:.o=.d) -c $< -o $@

# Retain the standard two-pass startup and final link from common.mk.
# Its compile step still owns the small packed reduction unit. Substitute
# precompiled objects for the other units without changing link order.
VX_APP_OBJS := $(foreach s,$(VX_SRCS),$(if $(filter $(DEVICE_SOURCE),$(s)),packed_device.o,\
               $(patsubst $(LIB_ROOT)/%.cpp,$(DEVICE_CACHE)/%.o,$(s))))
vx_start.o: private VX_SRCS := -MD -MP -MT vx_start.o -MF $(DEVICE_CACHE)/packed_device.d $(DEVICE_SOURCE)
vx_start.o: private VX_KMU_FLAG += -MD -MP -MT vx_start.o -MF $(DEVICE_CACHE)/startup.d
vx_start.o: $(DEVICE_OBJECTS) $(DEVICE_CACHE)/flags $(CACHE_RULES) $(VX_STARTUP_SRC) $(KERNEL_STARTUP)

-include $(CACHE_DEPS)
endif
