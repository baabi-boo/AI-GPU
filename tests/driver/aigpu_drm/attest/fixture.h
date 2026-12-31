/* SPDX-License-Identifier: Apache-2.0 */
#ifndef AIGPU_ATTEST_FIXTURE_H
#define AIGPU_ATTEST_FIXTURE_H

#include "../memory_fixture.h"
#include <aigpu/attest.h>

#include <openssl/evp.h>
#include <openssl/rand.h>

#define STRICT_POLICY (AG_ATTEST_PRIVATE_SLICE | AG_ATTEST_SOLE_CONTEXT \
                     | AG_ATTEST_NONADMIN | AG_ATTEST_UNRESET)
#define MANIFEST "fixture: rv64 tile, revision 7"

struct subject {
  struct arena user;
  struct ag_mock_file *admin;
  struct drm_aigpu_identity identity;
  struct ag_expectation expected;
};

static inline struct subject open_subject(void) {
  struct subject env = {0};
  struct drm_aigpu_layout layout = divide(3, 1);
  struct drm_aigpu_context context = create(2, 1, 0x5200);
  size_t i;

  env.user.device = probe();
  CHECK(!ag_mock_attest_enable(env.user.device, 7, MANIFEST, sizeof(MANIFEST), &env.identity));
  env.admin = client(env.user.device, 0, 1);
  CHECK(!CALL(env.admin, LAYOUT, layout));
  CHECK(layout.revision == 2);
  env.user.file = client(env.user.device, 101, 0);
  env.user.endpoint = bind_client(env.user.file);
  context.reservation.local_bytes = 32 * PAGE;
  context.reservation.system_bytes = 64 * PAGE;
  CHECK(!CALL(env.user.file, CONTEXT, context));
  env.user.context = context.handle;
  env.expected.context = context.handle;
  env.expected.revision = context.revision;
  env.expected.slice = 1;
  env.expected.uid = 101;
  env.expected.requirements = STRICT_POLICY;
  env.expected.minimum = context.reservation;
  for (i = 0; i < sizeof(env.expected.report_data); ++i) {
    env.expected.report_data[i] = i * 173 + 19;
  }
  return env;
}

static inline void end_subject(struct subject env) {
  CHECK(!ag_mock_close(env.admin));
  arena_close(env.user);
}

static inline void hash(const void *bytes, size_t length, __u8 *digest) {
  size_t size = 0;

  CHECK(EVP_Q_digest(NULL, "SHA256", NULL, bytes, length, digest, &size) == 1);
  CHECK(size == DRM_AIGPU_DIGEST_BYTES);
}

static inline struct drm_aigpu_challenge request(const struct ag_expectation *expected) {
  struct drm_aigpu_challenge result;
  __u8 nonce[DRM_AIGPU_NONCE_BYTES];

  CHECK(RAND_bytes(nonce, sizeof(nonce)) == 1);
  CHECK(!ag_attest_challenge(expected, nonce, &result));
  return result;
}

static inline struct drm_aigpu_evidence collect(const struct subject *env,
                                                const struct drm_aigpu_challenge *challenge) {
  struct drm_aigpu_evidence evidence;

  CHECK(!ag_attest_collect(&env->user.endpoint, challenge, &evidence));
  return evidence;
}

static inline void populate(struct subject *env) {
  struct arena arena = env->user;
  static const __u32 domains[] = {SYSTEM, LOCAL, MANAGED, MANAGED};
  unsigned int i;

  for (i = 0; i < 4; ++i) {
    struct ag_measurement *expected = &env->expected.objects[i];
    __u64 size = (i + 1) * PAGE;
    __u64 payload = size - (73 * i);
    __u8 *source = calloc(1, size);
    __u64 object = allocate(arena, domains[i], size);
    struct ag_progress progress;
    struct drm_aigpu_bo record;
    size_t j;

    CHECK(source != NULL);
    for (j = 0; j < payload; ++j) {
      source[j] = (j + 7) * (i + 17) + (j >> 8);
    }
    if (domains[i] == MANAGED) {
      for (j = 0; j < size; j += PAGE) {
        __u32 domain = (j / PAGE) % 2 ? LOCAL : SYSTEM;

        CHECK(!ag_prefetch(&arena.endpoint, arena.context, range(object, j, 1), PAGE, domain, &progress));
      }
    }
    put(arena, range(object, 0, 1), source, payload);
    CHECK(!ag_buffer_seal(&arena.endpoint, arena.context, object));
    CHECK(!ag_buffer_info(&arena.endpoint, arena.context, object, &record));
    CHECK(record.access == READ);
    CHECK(record.version == (payload + DRM_AIGPU_IO_BYTES - 1) / DRM_AIGPU_IO_BYTES + 1);
    expected->handle = object;
    expected->domain = domains[i];
    expected->bytes = size;
    expected->version = record.version;
    expected->role = 10 + i * 5;
    hash(source, size, expected->digest);
    free(source);
  }
  env->expected.count = 4;
}

#endif
