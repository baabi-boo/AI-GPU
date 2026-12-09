ROOT_DIR := $(realpath ../..)
include $(ROOT_DIR)/config.mk

all: stub rtlsim simx opae xrt aved

vm: stub simx

stub:
	$(MAKE) -C stub

simx:
	$(MAKE) -C simx

rtlsim:
	$(MAKE) -C rtlsim

opae:
	$(MAKE) -C opae

xrt:
	$(MAKE) -C xrt

aved:
	$(MAKE) -C aved

clean:
	$(MAKE) -C stub clean
	$(MAKE) -C simx clean
	$(MAKE) -C rtlsim clean
	$(MAKE) -C opae clean
	$(MAKE) -C xrt clean
	$(MAKE) -C aved clean

.PHONY: all stub simx rtlsim opae xrt aved clean

# Opt-in host-only codec. It is not linked into any default runtime backend.
DXA_LE128_INCLUDE := $(VORTEX_HOME)/sw/runtime/include/experimental
DXA_LE128_SOURCE := $(VORTEX_HOME)/sw/runtime/common/dxa_le128.cpp
DXA_LE128_CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -Werror -pedantic
DXA_LE128_ARCHIVE := $(CURDIR)/libvortex-dxa-le128.a
DXA_LE128_OBJ := $(CURDIR)/.dxa-le128/dxa_le128.o

.PHONY: dxa-le128 dxa-le128-clean dxa-le128-install
dxa-le128: $(DXA_LE128_ARCHIVE)

$(DXA_LE128_OBJ): $(DXA_LE128_SOURCE) $(DXA_LE128_INCLUDE)/dxa_le128.h $(ROOT_DIR)/config.mk
	@mkdir -p "$(@D)"
	$(CXX) $(DXA_LE128_CXXFLAGS) -I"$(DXA_LE128_INCLUDE)" -c "$<" -o "$@"

$(DXA_LE128_ARCHIVE): $(DXA_LE128_OBJ)
	$(AR) rcs "$@" "$<"

dxa-le128-clean:
	rm -f "$(DXA_LE128_ARCHIVE)" "$(DXA_LE128_OBJ)"

# Require an explicit destination so the optional archive and its header
# are installed together and the ordinary runtime install is unchanged.
dxa-le128-install: $(DXA_LE128_ARCHIVE)
	@test -n "$(DXA_LE128_INSTALLDIR)" || { echo "Set DXA_LE128_INSTALLDIR to an explicit prefix." >&2; exit 2; }
	mkdir -p "$(DXA_LE128_INSTALLDIR)/include" "$(DXA_LE128_INSTALLDIR)/lib"
	install -m 0644 "$(DXA_LE128_INCLUDE)/dxa_le128.h" "$(DXA_LE128_INSTALLDIR)/include/dxa_le128.h"
	install -m 0644 "$(DXA_LE128_ARCHIVE)" "$(DXA_LE128_INSTALLDIR)/lib/libvortex-dxa-le128.a"
