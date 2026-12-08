ROOT_DIR := $(realpath ..)
include $(ROOT_DIR)/config.mk

all:
	@:

clean:
	@:

.PHONY: all clean

# This separately selected SoC uses a production-only source closure.
P2_PROFILE_PYTHON ?= python3
P2_PROFILE_VERILATOR ?= verilator

.PHONY: p2-clean-paired-buffered
p2-clean-paired-buffered:
	@test "$(PROFILE)" = "aigpu-b2-tile" && test "$(XLEN)" = "64" || { \
		echo "p2-clean-paired-buffered requires an out-of-tree aigpu-b2-tile XLEN=64 configure" >&2; exit 2; }
	@set -eu; \
	profiles="$(CURDIR)/p2-profile-builds"; mkdir -p "$$profiles"; \
	run=$$(mktemp -d "$$profiles/clean-paired-buffered.XXXXXX"); \
	"$(P2_PROFILE_PYTHON)" -I -S -B "$(VORTEX_HOME)/hw/scripts/assemble_p139_clean_paired_buffer_profile.py" \
		--source-root "$(VORTEX_HOME)" --build-root "$(ROOT_DIR)" --out-dir "$$run/bundle"; \
	"$(P2_PROFILE_PYTHON)" -I -S -B "$(VORTEX_HOME)/hw/scripts/elaborate_p139_clean_paired_buffer_profile.py" \
		--source-root "$(VORTEX_HOME)" --build-root "$(ROOT_DIR)" --bundle "$$run/bundle" \
		--verilator "$(P2_PROFILE_VERILATOR)" --out-dir "$$run/elaboration"; \
	printf 'Selected hardware profile evidence: %s\n' "$$run"

# This is a hierarchy-preserving generic check, not the mapped synthesis target.
P2_PROFILE_YOSYS ?= yosys

.PHONY: p2-clean-paired-buffered-structural
p2-clean-paired-buffered-structural:
	@test "$(PROFILE)" = "aigpu-b2-tile" && test "$(XLEN)" = "64" || { \
		echo "p2-clean-paired-buffered-structural requires an out-of-tree aigpu-b2-tile XLEN=64 configure" >&2; exit 2; }
	@set -eu; \
	yosys=$$(command -v "$(P2_PROFILE_YOSYS)") || { echo "Set P2_PROFILE_YOSYS to the pinned OSS CAD Suite bin/yosys" >&2; exit 2; }; \
	if test "$${yosys#/}" = "$$yosys"; then yosys="$(CURDIR)/$$yosys"; fi; \
	profiles="$(CURDIR)/p2-profile-builds"; mkdir -p "$$profiles"; \
	run=$$(mktemp -d "$$profiles/clean-paired-buffered-structural.XXXXXX"); \
	"$(P2_PROFILE_PYTHON)" -I -S -B "$(VORTEX_HOME)/hw/scripts/assemble_p139_clean_paired_buffer_profile.py" \
		--source-root "$(VORTEX_HOME)" --build-root "$(ROOT_DIR)" --out-dir "$$run/bundle"; \
	"$(P2_PROFILE_PYTHON)" -I -S -B "$(VORTEX_HOME)/hw/scripts/synthesize_p140_clean_paired_buffer_profile.py" \
		--source-root "$(VORTEX_HOME)" --build-root "$(ROOT_DIR)" --bundle "$$run/bundle" \
		--yosys "$$yosys" --out-dir "$$run/structural"; \
	printf 'Selected hardware structural evidence: %s\n' "$$run"
