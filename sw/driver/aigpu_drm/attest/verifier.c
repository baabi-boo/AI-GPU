// SPDX-License-Identifier: Apache-2.0
#include "crypto.h"

#include <pthread.h>
#include <stdint.h>
#include <stdlib.h>
#include <time.h>

/* Slots are private verifier state. No ticket numbers cross the driver
 * boundary. The signed nonce binds the evidence to this verifier's
 * outstanding request even if two verifiers issue the same ticket. */
struct ag_slot {
  struct ag_expectation expected;
  __u8 nonce[DRM_AIGPU_NONCE_BYTES];
  __u64 ticket;
  __u64 expires_ns;
};

struct ag_verifier {
  pthread_mutex_t lock;
  struct drm_aigpu_identity trusted;
  struct ag_verifier_options options;
  struct ag_verifier_stats stats;
  struct ag_slot slots[];
};

static int ag_now_ns(__u64 *out) {
  const __u64 billion = 1000000000;
  struct timespec time;

  if (clock_gettime(CLOCK_MONOTONIC, &time)) {
    return -errno;
  }
  if (time.tv_sec < 0 || time.tv_nsec < 0 || (__u64)time.tv_nsec >= billion
      || (__u64)time.tv_sec > (UINT64_MAX - time.tv_nsec) / billion) {
    return -EOVERFLOW;
  }
  *out = (__u64)time.tv_sec * billion + time.tv_nsec;
  return 0;
}

int ag_verifier_new(const struct drm_aigpu_identity *trusted, struct ag_verifier_options options,
                    struct ag_verifier **out) {
  struct ag_verifier *verifier;
  int rc;

  if (!out || !options.capacity || options.capacity > AG_ATTEST_MAX_PENDING || options.reserved
      || !options.lifetime_ns || options.lifetime_ns > AG_ATTEST_MAX_LIFETIME_NS) {
    return -EINVAL;
  }
  rc = ag_identity_valid(trusted);
  if (rc) {
    return rc;
  }
  verifier = calloc(1, sizeof(*verifier) + options.capacity * sizeof(struct ag_slot));
  if (!verifier) {
    return -ENOMEM;
  }
  rc = pthread_mutex_init(&verifier->lock, NULL);
  if (rc) {
    free(verifier);
    return -rc;
  }
  verifier->trusted = *trusted;
  verifier->options = options;
  *out = verifier;
  return 0;
}

static void ag_retire(struct ag_verifier *verifier, struct ag_slot *slot) {
  memset(slot, 0, sizeof(*slot));
  --verifier->stats.pending;
}

/* Distinguish an expiration first observed by this operation from an
 * unknown, consumed, canceled or previously reaped ticket. */
static int ag_reap(struct ag_verifier *verifier, __u64 ticket, __u64 now) {
  int rc = 0;
  __u32 i;

  for (i = 0; i < verifier->options.capacity; ++i) {
    struct ag_slot *slot = &verifier->slots[i];

    if (slot->ticket && slot->expires_ns <= now) {
      if (slot->ticket == ticket) {
        rc = -ETIMEDOUT;
      }
      ag_retire(verifier, slot);
      ++verifier->stats.expired;
    }
  }
  return rc;
}

static int ag_book(struct ag_verifier *verifier, const struct ag_expectation *expected,
                   struct ag_pending *pending) {
  struct ag_verifier_stats *stats = &verifier->stats;
  struct ag_slot *free_slot = NULL;
  __u64 now;
  __u32 i;
  int rc = ag_now_ns(&now);

  if (rc) {
    return rc;
  }
  ag_reap(verifier, 0, now);
  if (stats->issued == UINT64_MAX || verifier->options.lifetime_ns > UINT64_MAX - now) {
    return -EOVERFLOW;
  }
  for (i = 0; i < verifier->options.capacity; ++i) {
    struct ag_slot *slot = &verifier->slots[i];

    if (!slot->ticket) {
      free_slot = slot;
    } else if (!memcmp(slot->nonce, pending->challenge.nonce, sizeof(slot->nonce))) {
      return -EIO;
    }
  }
  if (!free_slot) {
    return -ENOSPC;
  }
  free_slot->expected = *expected;
  memcpy(free_slot->nonce, pending->challenge.nonce, sizeof(free_slot->nonce));
  free_slot->ticket = ++stats->issued;
  free_slot->expires_ns = now + verifier->options.lifetime_ns;
  pending->ticket = free_slot->ticket;
  pending->expires_ns = free_slot->expires_ns;
  if (++stats->pending > stats->peak_pending) {
    stats->peak_pending = stats->pending;
  }
  return 0;
}

int ag_verifier_issue(struct ag_verifier *verifier, const struct ag_expectation *expected,
                      struct ag_pending *out) {
  struct ag_pending pending;
  __u8 nonce[DRM_AIGPU_NONCE_BYTES];
  int rc;

  if (!verifier || !expected || !out) {
    return -EINVAL;
  }
  if (RAND_bytes(nonce, sizeof(nonce)) != 1) {
    return -EIO;
  }
  rc = ag_attest_challenge(expected, nonce, &pending.challenge);
  if (rc) {
    return rc;
  }
  pthread_mutex_lock(&verifier->lock);
  rc = ag_book(verifier, expected, &pending);
  if (!rc) {
    *out = pending;
  }
  pthread_mutex_unlock(&verifier->lock);
  return rc;
}

static int ag_pending_slot(struct ag_verifier *verifier, __u64 ticket, struct ag_slot **out) {
  __u64 now;
  __u32 i;
  int rc = ag_now_ns(&now);

  if (!rc) {
    rc = ag_reap(verifier, ticket, now);
  }
  if (rc) {
    return rc;
  }
  for (i = 0; i < verifier->options.capacity; ++i) {
    if (verifier->slots[i].ticket == ticket) {
      *out = &verifier->slots[i];
      return 0;
    }
  }
  return -ENOENT;
}

static int ag_accept(struct ag_verifier *verifier, struct ag_slot *slot,
                     const struct drm_aigpu_evidence *evidence, struct ag_claims *out) {
  struct ag_verifier_stats *stats = &verifier->stats;
  struct ag_claims claims;
  __u64 now;
  int checked;
  int rc;

  checked = ag_attest_verify(&verifier->trusted, &slot->expected, slot->nonce, evidence, &claims);
  // Recheck the deadline after verification and before releasing claims.
  rc = ag_now_ns(&now);
  if (!rc) {
    rc = ag_reap(verifier, slot->ticket, now);
  }
  if (rc) {
    return rc;
  }
  if (checked) {
    if (stats->rejected != UINT64_MAX) {
      ++stats->rejected;
    }
    return checked;
  }
  if (claims.sequence > stats->highest_sequence) {
    stats->highest_sequence = claims.sequence;
  }
  ++stats->accepted;
  ag_retire(verifier, slot);
  *out = claims;
  return 0;
}

int ag_verifier_finish(struct ag_verifier *verifier, __u64 ticket,
                       const struct drm_aigpu_evidence *evidence, struct ag_claims *out) {
  struct ag_slot *slot;
  int rc;

  if (!verifier || !ticket || !evidence || !out) {
    return -EINVAL;
  }
  pthread_mutex_lock(&verifier->lock);
  rc = ag_pending_slot(verifier, ticket, &slot);
  if (!rc) {
    rc = ag_accept(verifier, slot, evidence, out);
  }
  pthread_mutex_unlock(&verifier->lock);
  return rc;
}

int ag_verifier_cancel(struct ag_verifier *verifier, __u64 ticket) {
  struct ag_slot *slot;
  int rc;

  if (!verifier || !ticket) {
    return -EINVAL;
  }
  pthread_mutex_lock(&verifier->lock);
  rc = ag_pending_slot(verifier, ticket, &slot);
  if (!rc) {
    ag_retire(verifier, slot);
    ++verifier->stats.canceled;
  }
  pthread_mutex_unlock(&verifier->lock);
  return rc;
}

int ag_verifier_snapshot(struct ag_verifier *verifier, struct ag_verifier_stats *out) {
  __u64 now;
  int rc;

  if (!verifier || !out) {
    return -EINVAL;
  }
  pthread_mutex_lock(&verifier->lock);
  rc = ag_now_ns(&now);
  if (!rc) {
    ag_reap(verifier, 0, now);
    *out = verifier->stats;
  }
  pthread_mutex_unlock(&verifier->lock);
  return rc;
}

void ag_verifier_destroy(struct ag_verifier *verifier) {
  if (verifier) {
    pthread_mutex_destroy(&verifier->lock);
    free(verifier);
  }
}
