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

# Optional fixed-profile host submission state machine. Not a runtime backend.
DXA_BATCH_SOURCE := $(VORTEX_HOME)/sw/runtime/common/dxa_guarded_batch.cpp
DXA_BATCH_ARCHIVE := $(CURDIR)/libvortex-dxa-guarded-batch.a
DXA_BATCH_OBJ := $(CURDIR)/.dxa-guarded-batch/dxa_guarded_batch.o
DXA_BATCH_CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -Wconversion -Wsign-conversion -Werror -pedantic-errors

.PHONY: dxa-guarded-batch dxa-guarded-batch-clean dxa-guarded-batch-install
dxa-guarded-batch: $(DXA_BATCH_ARCHIVE) dxa-le128

$(DXA_BATCH_OBJ): $(DXA_BATCH_SOURCE) $(DXA_LE128_INCLUDE)/dxa_guarded_batch.h $(DXA_LE128_INCLUDE)/dxa_le128.h $(ROOT_DIR)/config.mk
	@mkdir -p "$(@D)"
	$(CXX) $(DXA_BATCH_CXXFLAGS) -I"$(DXA_LE128_INCLUDE)" -c "$<" -o "$@"

$(DXA_BATCH_ARCHIVE): $(DXA_BATCH_OBJ)
	$(AR) rcs "$@" "$<"

dxa-guarded-batch-clean:
	rm -f "$(DXA_BATCH_ARCHIVE)" "$(DXA_BATCH_OBJ)"

# Install both explicitly opted-in libraries in dependency order. No normal
# runtime install target depends on this target or either experimental header.
dxa-guarded-batch-install: dxa-guarded-batch
	@test -n "$(DXA_BATCH_INSTALLDIR)" || { echo "Set DXA_BATCH_INSTALLDIR to an explicit prefix." >&2; exit 2; }
	$(MAKE) dxa-le128-install DXA_LE128_INSTALLDIR="$(DXA_BATCH_INSTALLDIR)"
	install -m 0644 "$(DXA_LE128_INCLUDE)/dxa_guarded_batch.h" "$(DXA_BATCH_INSTALLDIR)/include/dxa_guarded_batch.h"
	install -m 0644 "$(DXA_BATCH_ARCHIVE)" "$(DXA_BATCH_INSTALLDIR)/lib/libvortex-dxa-guarded-batch.a"

# Optional typed client for the fixed P168 transport; not a runtime backend.
DXA_TRANSPORT_SOURCE := $(VORTEX_HOME)/sw/runtime/common/dxa_transport_client.cpp
DXA_TRANSPORT_ARCHIVE := $(CURDIR)/libvortex-dxa-transport-client.a
DXA_TRANSPORT_OBJ := $(CURDIR)/.dxa-transport-client/dxa_transport_client.o
DXA_TRANSPORT_CXXFLAGS ?= -std=c++17 -O2 -Wall -Wextra -Wconversion -Wsign-conversion -Werror -pedantic-errors

.PHONY: dxa-transport-client dxa-transport-client-clean dxa-transport-client-install
dxa-transport-client: $(DXA_TRANSPORT_ARCHIVE) dxa-guarded-batch

$(DXA_TRANSPORT_OBJ): $(DXA_TRANSPORT_SOURCE) $(DXA_LE128_INCLUDE)/dxa_transport_client.h $(DXA_LE128_INCLUDE)/dxa_guarded_batch.h $(DXA_LE128_INCLUDE)/dxa_le128.h $(ROOT_DIR)/config.mk
	@mkdir -p "$(@D)"
	$(CXX) $(DXA_TRANSPORT_CXXFLAGS) -I"$(DXA_LE128_INCLUDE)" -c "$<" -o "$@"

$(DXA_TRANSPORT_ARCHIVE): $(DXA_TRANSPORT_OBJ)
	$(AR) rcs "$@" "$<"

dxa-transport-client-clean:
	rm -f "$(DXA_TRANSPORT_ARCHIVE)" "$(DXA_TRANSPORT_OBJ)"

dxa-transport-client-install: dxa-transport-client
	@test -n "$(DXA_TRANSPORT_INSTALLDIR)" || { echo "Set DXA_TRANSPORT_INSTALLDIR to an explicit prefix." >&2; exit 2; }
	$(MAKE) dxa-guarded-batch-install DXA_BATCH_INSTALLDIR="$(DXA_TRANSPORT_INSTALLDIR)"
	install -m 0644 "$(DXA_LE128_INCLUDE)/dxa_transport_client.h" "$(DXA_TRANSPORT_INSTALLDIR)/include/dxa_transport_client.h"
	install -m 0644 "$(DXA_TRANSPORT_ARCHIVE)" "$(DXA_TRANSPORT_INSTALLDIR)/lib/libvortex-dxa-transport-client.a"

# Opt-in LE128 command-line authoring/inspection. This links only the host
# codec; no simulator, driver, or hardware backend is built for this target.
DXA_LE128_TOOL_SOURCE := $(VORTEX_HOME)/sw/runtime/tools/dxa_le128
DXA_LE128_TOOL_DIR := $(CURDIR)/.dxa-le128-tool
DXA_LE128_TOOL_EXE := $(CURDIR)/dxa-le128
DXA_LE128_TOOL_PARTS := dxa_le128_tool_main dxa_le128_tool
DXA_LE128_TOOL_OBJS := $(addprefix $(DXA_LE128_TOOL_DIR)/,$(addsuffix .o,$(DXA_LE128_TOOL_PARTS)))
DXA_LE128_TOOL_FLAGS := -std=c++17 -O2 -Wall -Wextra -Wconversion -Wsign-conversion -Werror -pedantic-errors

.PHONY: dxa-le128-tool dxa-le128-tool-clean
dxa-le128-tool: $(DXA_LE128_TOOL_EXE)

$(DXA_LE128_TOOL_OBJS): $(DXA_LE128_TOOL_DIR)/%.o: $(DXA_LE128_TOOL_SOURCE)/%.cpp \
		$(DXA_LE128_TOOL_SOURCE)/dxa_le128_tool.h $(DXA_LE128_INCLUDE)/dxa_le128.h $(ROOT_DIR)/config.mk Makefile
	@mkdir -p "$(@D)"
	$(CXX) $(DXA_LE128_TOOL_FLAGS) -I"$(DXA_LE128_INCLUDE)" -MMD -MP -MF "$(@:.o=.d)" -c "$<" -o "$@"

$(DXA_LE128_TOOL_EXE): $(DXA_LE128_TOOL_OBJS) $(DXA_LE128_ARCHIVE)
	$(CXX) $(LDFLAGS) $(DXA_LE128_TOOL_OBJS) "$(DXA_LE128_ARCHIVE)" -o "$@.tmp"
	mv -f -- "$@.tmp" "$@"

-include $(DXA_LE128_TOOL_OBJS:.o=.d)

dxa-le128-tool-clean:
	rm -f -- "$(DXA_LE128_TOOL_EXE)" "$(DXA_LE128_TOOL_EXE).tmp" $(DXA_LE128_TOOL_OBJS) $(DXA_LE128_TOOL_OBJS:.o=.d)

# Byte-exact payload-image builder for the standalone simulator only.
DXA_PAYLOAD_IMAGE_SOURCE := $(VORTEX_HOME)/sw/runtime/tools/dxa_payload_image
DXA_PAYLOAD_IMAGE_DIR := $(CURDIR)/.dxa-payload-image
DXA_PAYLOAD_IMAGE_EXE := $(CURDIR)/dxa-payload-image
DXA_PAYLOAD_IMAGE_PARTS := dxa_payload_image_main dxa_payload_image
DXA_PAYLOAD_IMAGE_OBJS := $(addprefix $(DXA_PAYLOAD_IMAGE_DIR)/,$(addsuffix .o,$(DXA_PAYLOAD_IMAGE_PARTS)))
DXA_PAYLOAD_IMAGE_FLAGS := -std=c++17 -O2 -Wall -Wextra -Wconversion -Wsign-conversion -Werror -pedantic-errors

.PHONY: dxa-payload-image-tool dxa-payload-image-clean
dxa-payload-image-tool: $(DXA_PAYLOAD_IMAGE_EXE)

$(DXA_PAYLOAD_IMAGE_OBJS): $(DXA_PAYLOAD_IMAGE_DIR)/%.o: $(DXA_PAYLOAD_IMAGE_SOURCE)/%.cpp \
		$(DXA_PAYLOAD_IMAGE_SOURCE)/dxa_payload_image.h $(ROOT_DIR)/config.mk Makefile
	@mkdir -p "$(@D)"
	$(CXX) $(DXA_PAYLOAD_IMAGE_FLAGS) -MMD -MP -MF "$(@:.o=.d)" -c "$<" -o "$@"

$(DXA_PAYLOAD_IMAGE_EXE): $(DXA_PAYLOAD_IMAGE_OBJS)
	$(CXX) $(LDFLAGS) $(DXA_PAYLOAD_IMAGE_OBJS) -o "$@.tmp"
	mv -f -- "$@.tmp" "$@"

-include $(DXA_PAYLOAD_IMAGE_OBJS:.o=.d)

dxa-payload-image-clean:
	rm -f -- "$(DXA_PAYLOAD_IMAGE_EXE)" "$(DXA_PAYLOAD_IMAGE_EXE).tmp" $(DXA_PAYLOAD_IMAGE_OBJS) $(DXA_PAYLOAD_IMAGE_OBJS:.o=.d)
