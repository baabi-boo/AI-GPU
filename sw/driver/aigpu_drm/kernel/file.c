// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "device.h"

#include <uapi/drm/aigpu_queue.h>
#include <uapi/drm/aigpu_attest.h>
#include <uapi/drm/aigpu_service.h>
#include <uapi/drm/aigpu_checkpoint.h>
#include <drm/drm_file.h>
#include <drm/drm_ioctl.h>
#include <linux/capability.h>
#include <linux/cred.h>
#include <linux/module.h>
#include <linux/poll.h>
#include <linux/slab.h>
#include <linux/user_namespace.h>

static int ag_drm_open(struct drm_device *drm, struct drm_file *client) {
  struct ag_kernel *kernel = ag_kernel_device(drm);
  struct ag_file *file;
  int token, rc;

  if (!drm_dev_enter(drm, &token)) {
    return -ENODEV;
  }
  file = kzalloc(sizeof(*file), GFP_KERNEL_ACCOUNT);
  if (!file) {
    drm_dev_exit(token);
    return -ENOMEM;
  }
  mutex_lock(&kernel->lock);
  rc = ag_attach(&kernel->core, file, from_kuid(&init_user_ns, current_euid()),
                 capable(CAP_SYS_ADMIN));
  mutex_unlock(&kernel->lock);
  if (rc) {
    kfree(file);
  } else {
    client->driver_priv = file;
  }
  drm_dev_exit(token);
  return rc;
}

static void ag_drm_close(struct drm_device *drm, struct drm_file *client) {
  struct ag_kernel *kernel = ag_kernel_device(drm);
  struct ag_file *file = client->driver_priv;

  if (!file) {
    return;
  }
  /* DRM retains the device allocation until the last file goes away.
   * This path has no MMIO or PCI dependencies after unplug. */
  mutex_lock(&kernel->lock);
  ag_detach(file);
  mutex_unlock(&kernel->lock);
  wake_up_all(&kernel->events);
  kfree(file);
}

static bool ag_same_principal(const struct ag_file *file) {
  return file->uid == from_kuid(&init_user_ns, current_euid())
      && (!file->admin || capable(CAP_SYS_ADMIN));
}

static int ag_run(struct drm_device *drm, struct drm_file *client, unsigned int command,
                  void *payload) {
  struct ag_kernel *kernel = ag_kernel_device(drm);
  struct ag_file *file = client->driver_priv;
  int token, rc;

  if (!ag_same_principal(file)) {
    return -EACCES;
  }
  if (!drm_dev_enter(drm, &token)) {
    return -ENODEV;
  }
  mutex_lock(&kernel->lock);
  rc = ag_ioctl(file, command, payload, _IOC_SIZE(command));
  mutex_unlock(&kernel->lock);
  drm_dev_exit(token);
  if (ag_notifies(command, payload, rc)) {
    wake_up_all(&kernel->events);
  }
  return rc;
}

static int ag_info_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_QUERY, payload);
}

static int ag_layout_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_LAYOUT, payload);
}

static int ag_slice_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_SLICE, payload);
}

static int ag_context_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_CONTEXT, payload);
}

static int ag_event_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_EVENT, payload);
}

static int ag_memory_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_MEMORY, payload);
}

static int ag_bo_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_BO, payload);
}

static int ag_bind_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_BIND, payload);
}

static int ag_translate_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_TRANSLATE, payload);
}

static int ag_transfer_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_TRANSFER, payload);
}

static int ag_residency_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_RESIDENCY, payload);
}

static int ag_fault_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_FAULT, payload);
}

static int ag_queue_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_QUEUE, payload);
}

static int ag_submit_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_SUBMIT, payload);
}

static int ag_doorbell_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_DOORBELL, payload);
}

static int ag_inspect_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_INSPECT, payload);
}

static int ag_step_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_STEP, payload);
}

static int ag_health_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_HEALTH, payload);
}

static int ag_health_log_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_HEALTH_LOG, payload);
}

static int ag_recover_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_RECOVER, payload);
}

static int ag_attest_info_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_ATTEST_INFO, payload);
}

static int ag_attest_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_ATTEST, payload);
}

static int ag_cache_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_CACHE, payload);
}

static int ag_tier_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_TIER, payload);
}

static int ag_trim_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_TRIM, payload);
}

static int ag_service_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_SERVICE, payload);
}

static int ag_image_ioctl(struct drm_device *drm, void *payload, struct drm_file *client) {
  return ag_run(drm, client, DRM_IOCTL_AIGPU_PAGE_IMAGE, payload);
}

static const struct drm_ioctl_desc ag_ioctls[] = {
  DRM_IOCTL_DEF_DRV(AIGPU_QUERY, ag_info_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_LAYOUT, ag_layout_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_SLICE, ag_slice_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_CONTEXT, ag_context_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_EVENT, ag_event_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_MEMORY, ag_memory_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_BO, ag_bo_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_BIND, ag_bind_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_TRANSLATE, ag_translate_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_TRANSFER, ag_transfer_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_RESIDENCY, ag_residency_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_FAULT, ag_fault_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_QUEUE, ag_queue_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_SUBMIT, ag_submit_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_DOORBELL, ag_doorbell_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_INSPECT, ag_inspect_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_STEP, ag_step_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_HEALTH, ag_health_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_HEALTH_LOG, ag_health_log_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_RECOVER, ag_recover_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_ATTEST_INFO, ag_attest_info_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_ATTEST, ag_attest_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_CACHE, ag_cache_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_TIER, ag_tier_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_TRIM, ag_trim_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_SERVICE, ag_service_ioctl, DRM_RENDER_ALLOW),
  DRM_IOCTL_DEF_DRV(AIGPU_PAGE_IMAGE, ag_image_ioctl, DRM_RENDER_ALLOW),
};

static __poll_t ag_poll(struct file *filp, struct poll_table_struct *table) {
  struct drm_file *client = filp->private_data;
  struct ag_file *file = client->driver_priv;
  struct ag_kernel *kernel = container_of(file->device, struct ag_kernel, core);
  __poll_t mask = 0;

  if (!ag_same_principal(file)) {
    return EPOLLERR;
  }
  poll_wait(filp, &kernel->events, table);
  mutex_lock(&kernel->lock);
  if (kernel->core.removed) {
    mask = EPOLLERR | EPOLLHUP;
  } else if (file->history.latest != file->history.acknowledged) {
    mask = EPOLLIN | EPOLLRDNORM;
  }
  mutex_unlock(&kernel->lock);
  return mask;
}

/* DRM core permits extensible payloads. This experimental driver uses
 * exact-size layouts, including when invoked through a compat file. */
static bool ag_valid_command(unsigned int command) {
  unsigned int number = DRM_IOCTL_NR(command);

  /* Private shmem objects are never DRM handles. Do not import PRIME
   * buffers, open named objects or allocate uncharged core objects. */
  if (number < DRM_COMMAND_BASE) {
    return number == DRM_IOCTL_NR(DRM_IOCTL_VERSION) || number == DRM_IOCTL_NR(DRM_IOCTL_GET_CAP);
  }
  return number < DRM_COMMAND_END && ag_command_size(command) > 0;
}

static long ag_unlocked_ioctl(struct file *filp, unsigned int command, unsigned long arg) {
  if (!ag_valid_command(command)) {
    return -ENOTTY;
  }
  return drm_ioctl(filp, command, arg);
}

#ifdef CONFIG_COMPAT
static long ag_compat_ioctl(struct file *filp, unsigned int command, unsigned long arg) {
  if (!ag_valid_command(command)) {
    return -ENOTTY;
  }
  return drm_compat_ioctl(filp, command, arg);
}
#endif

static const struct file_operations ag_fops = {
  .owner = THIS_MODULE,
  .open = drm_open,
  .release = drm_release,
  .unlocked_ioctl = ag_unlocked_ioctl,
#ifdef CONFIG_COMPAT
  .compat_ioctl = ag_compat_ioctl,
#endif
  .poll = ag_poll,
  .llseek = noop_llseek,
};

const struct drm_driver ag_driver = {
  .name = "aigpu_drm",
  .desc = "AI-GPU B2 experimental control plane",
  .major = 1,
  .minor = 0,
  .driver_features = DRIVER_RENDER | DRIVER_GEM,
  .open = ag_drm_open,
  .postclose = ag_drm_close,
  .ioctls = ag_ioctls,
  .num_ioctls = ARRAY_SIZE(ag_ioctls),
  .fops = &ag_fops,
};
