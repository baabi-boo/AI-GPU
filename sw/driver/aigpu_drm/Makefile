# SPDX-License-Identifier: Apache-2.0
ROOT_DIR := $(realpath ../../..)
include $(ROOT_DIR)/config.mk

SRC := $(VORTEX_HOME)/sw/driver/aigpu_drm
OUT := obj/$(if $(SANITIZE),$(SANITIZE),release)
LIB := $(OUT)/libaigpu_drm_mock.a
COMMON := common/pci.c common/device.c common/events.c common/layout.c common/context.c common/audit.c
COMMON += memory/object.c memory/table.c memory/bind.c memory/translate.c memory/transfer.c memory/audit.c
COMMON += memory/residency.c memory/fault.c
COMMON += queue/control.c queue/submit.c queue/dispatch.c queue/audit.c queue/packet.c
COMMON += health/sensor.c health/capture.c health/update.c health/control.c health/audit.c
COMMON += attest/wire.c attest/validate.c attest/control.c
COMMON += tier/codec.c tier/cache.c tier/control.c tier/policy.c tier/audit.c
COMMON += service/balance.c service/walk.c service/planning.c service/control.c
COMMON += checkpoint/image.c
MOCK := mock/device.c mock/image.c mock/ioctl.c mock/vfio.c mock/storage.c mock/executor.c
MOCK += mock/health.c
CONTROL := userspace/vfio.c userspace/snapshot.c userspace/placement.c userspace/event.c
CONTROL += userspace/object.c userspace/vm.c userspace/transfer.c userspace/residency.c
CONTROL += userspace/queue.c userspace/batch.c userspace/blit.c
CONTROL += userspace/health.c userspace/monitor.c
CONTROL += userspace/attest.c
CONTROL += userspace/tier.c userspace/trim.c
CONTROL += userspace/service.c userspace/pager.c
CONTROL += userspace/block.c userspace/checkpoint.c
OBJECTS := $(addprefix $(OUT)/,$(COMMON:.c=.o) $(MOCK:.c=.o) $(CONTROL:.c=.o))
KOUT := $(CURDIR)/obj/kernel
KFILES := Kbuild $(COMMON) common/internal.h kernel/module.c kernel/file.c kernel/interrupt.c \
          kernel/sysfs.c kernel/device.h include/uapi/drm/aigpu_drm.h include/aigpu/pci.h
KFILES += kernel/gem.c memory/memory.h include/uapi/drm/aigpu_memory.h
KFILES += queue/internal.h include/aigpu/packet.h include/uapi/drm/aigpu_queue.h
KFILES += health/internal.h health/state.h include/aigpu/sensor.h include/uapi/drm/aigpu_health.h
KFILES += kernel/sensor.c kernel/ras.c kernel/hwmon.c
KFILES += attest/format.h attest/internal.h include/aigpu/claims.h include/uapi/drm/aigpu_attest.h
KFILES += tier/internal.h tier/rules.h include/uapi/drm/aigpu_tier.h
KFILES += service/internal.h service/balance.h include/uapi/drm/aigpu_service.h
KFILES += checkpoint/internal.h include/uapi/drm/aigpu_checkpoint.h
CFLAGS += -std=c17 -D_POSIX_C_SOURCE=200809L -Wall -Wextra -Werror -Wpedantic -fPIC -pthread
CFLAGS += -I$(SRC)/include
ifneq ($(strip $(SANITIZE)),)
CFLAGS += -g -O1 -fno-omit-frame-pointer -fsanitize=$(SANITIZE) -fno-sanitize-recover=all
else
CFLAGS += -O2
endif

.PHONY: all module
all: $(LIB)

$(OUT)/%.o: $(SRC)/%.c Makefile
	@mkdir -p $(dir $@)
	$(CC) $(CFLAGS) -MMD -MP -c $< -o $@

$(LIB): $(OBJECTS)
	$(AR) rcs $@ $^

# Never let Kbuild write into the source tree, even on older kernels.
# KDIR is explicit. No install, module loading, or live endpoint access.
module:
	@test -n "$(KDIR)" && test -f "$(KDIR)/Makefile" || { echo 'Set KDIR to a prepared kernel build tree.'; exit 2; }
	@mkdir -p $(KOUT)
	@cd $(SRC) && cp --parents -p $(KFILES) $(KOUT)
	$(MAKE) -C $(abspath $(KDIR)) M=$(KOUT) W=1 modules

-include $(OBJECTS:.o=.d)
