// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "format.h"

/* One ordered schema for host-independent numerical values. Preflight
 * every field so edits cannot silently truncate the signed suffix. */
struct ag_wire {
  const __u8 *input;
  __u8 *output;
  size_t position;
  int error;
};

static void ag_field(struct ag_wire *wire, __u8 *bytes, size_t size) {
  if (wire->error) {
    return;
  }
  if (size > DRM_AIGPU_SIGNED_BYTES - wire->position) {
    wire->error = -EOVERFLOW;
    return;
  }
  if (wire->input) {
    memcpy(bytes, wire->input + wire->position, size);
  } else {
    memcpy(wire->output + wire->position, bytes, size);
  }
  wire->position += size;
}

static void ag_word(struct ag_wire *wire, __u32 *value) {
  __u8 bytes[4];
  unsigned int i;

  if (wire->input) {
    ag_field(wire, bytes, sizeof(bytes));
    if (!wire->error) {
      *value = 0;
      for (i = 0; i < sizeof(bytes); ++i) {
        *value |= (__u32)bytes[i] << (8 * i);
      }
    }
  } else {
    for (i = 0; i < sizeof(bytes); ++i) {
      bytes[i] = *value >> (8 * i);
    }
    ag_field(wire, bytes, sizeof(bytes));
  }
}

static void ag_wide(struct ag_wire *wire, __u64 *value) {
  __u32 low = *value;
  __u32 high = *value >> 32;

  ag_word(wire, &low);
  ag_word(wire, &high);
  if (wire->input && !wire->error) {
    *value = ((__u64)high << 32) | low;
  }
}

static void ag_wire_identity(struct ag_wire *wire, struct drm_aigpu_identity *identity) {
  ag_word(wire, &identity->provider);
  ag_word(wire, &identity->signature);
  ag_word(wire, &identity->digest);
  ag_word(wire, &identity->security_version);
  ag_field(wire, identity->instance, sizeof(identity->instance));
  ag_field(wire, identity->public_key, sizeof(identity->public_key));
  ag_field(wire, identity->manifest, sizeof(identity->manifest));
}

static void ag_wire_resources(struct ag_wire *wire, struct drm_aigpu_resources *resources) {
  ag_wide(wire, &resources->clusters);
  ag_wide(wire, &resources->cache_banks);
  ag_wide(wire, &resources->channels);
  ag_wide(wire, &resources->queues);
  ag_wide(wire, &resources->local_bytes);
  ag_wide(wire, &resources->system_bytes);
}

static void ag_wire_object(struct ag_wire *wire, struct ag_measurement *object) {
  ag_wide(wire, &object->handle);
  ag_wide(wire, &object->version);
  ag_wide(wire, &object->bytes);
  ag_word(wire, &object->domain);
  ag_word(wire, &object->role);
  ag_field(wire, object->digest, sizeof(object->digest));
}

static int ag_wire_claims(struct ag_wire *wire, struct ag_claims *claims) {
  static const __u8 magic[8] = {'A', 'I', 'G', 'P', 'U', 'S', 'W', '1'};
  __u8 domain[8];
  __u32 version = AG_ATTEST_FORMAT;
  __u32 size = DRM_AIGPU_SIGNED_BYTES;
  __u64 reserved = 0;
  unsigned int i;

  memcpy(domain, magic, sizeof(magic));
  ag_field(wire, domain, sizeof(domain));
  ag_word(wire, &version);
  ag_word(wire, &size);
  if (memcmp(domain, magic, sizeof(magic)) || version != AG_ATTEST_FORMAT
      || size != DRM_AIGPU_SIGNED_BYTES) {
    return -EPROTONOSUPPORT;
  }
  ag_wire_identity(wire, &claims->identity);
  ag_wide(wire, &claims->sequence);
  ag_wide(wire, &claims->context);
  ag_wide(wire, &claims->revision);
  ag_word(wire, &claims->slice);
  ag_word(wire, &claims->uid);
  ag_word(wire, &claims->owner_uid);
  ag_word(wire, &claims->administrator);
  ag_word(wire, &claims->contexts);
  ag_word(wire, &claims->count);
  ag_wide(wire, &claims->resets);
  ag_wide(wire, &claims->capabilities);
  ag_wire_resources(wire, &claims->resources);
  ag_wide(wire, &claims->reservation.queues);
  ag_wide(wire, &claims->reservation.local_bytes);
  ag_wide(wire, &claims->reservation.system_bytes);
  ag_field(wire, claims->nonce, sizeof(claims->nonce));
  ag_field(wire, claims->report_data, sizeof(claims->report_data));
  for (i = 0; i < DRM_AIGPU_ATTEST_OBJECTS; ++i) {
    ag_wire_object(wire, &claims->objects[i]);
  }
  ag_wide(wire, &reserved);
  if (wire->error) {
    return wire->error;
  }
  return !reserved && wire->position == DRM_AIGPU_SIGNED_BYTES ? 0 : -EPROTO;
}

int ag_encode_claims(const struct ag_claims *claims, __u8 payload[DRM_AIGPU_SIGNED_BYTES]) {
  struct ag_wire wire = { .output = payload };
  struct ag_claims value;
  int rc;

  if (!claims || !payload) {
    return -EINVAL;
  }
  rc = ag_claims_valid(claims);
  if (rc) {
    return rc;
  }
  value = *claims;
  return ag_wire_claims(&wire, &value);
}

int ag_decode_claims(const __u8 payload[DRM_AIGPU_SIGNED_BYTES], struct ag_claims *out) {
  struct ag_wire wire = { .input = payload };
  struct ag_claims value = {0};
  int rc;

  if (!payload || !out) {
    return -EINVAL;
  }
  rc = ag_wire_claims(&wire, &value);
  if (!rc) {
    rc = ag_claims_valid(&value);
  }
  if (!rc) {
    *out = value;
  }
  return rc;
}
