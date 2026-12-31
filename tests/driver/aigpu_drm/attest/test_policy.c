// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"

static void measurements(void) {
  struct subject env = open_subject();
  struct arena arena = env.user;
  struct drm_aigpu_challenge challenge;
  struct drm_aigpu_evidence evidence;
  struct drm_aigpu_attest_info info;
  struct drm_aigpu_layout layout = divide(3, 1);
  struct ag_claims claims;
  struct ag_measurement *managed;
  struct ag_progress progress;
  struct ag_page_status pages[4];
  struct drm_aigpu_memory previous;
  struct drm_aigpu_memory after;
  unsigned int i;

  populate(&env);
  challenge = request(&env.expected);
  managed = &env.expected.objects[3];
  CHECK(!ag_pages(&arena.endpoint, arena.context, range(managed->handle, 0, managed->version),
                  4, 1, pages, &progress));
  for (i = 0; i < 4; ++i) {
    CHECK(pages[i].marks & DRM_AIGPU_MARK_ACCESSED);
    CHECK(pages[i].marks & DRM_AIGPU_MARK_DIRTY);
  }
  previous = accounting(arena);
  evidence = collect(&env, &challenge);
  after = accounting(arena);
  CHECK(!memcmp(&previous, &after, sizeof(after)));
  CHECK(!ag_pages(&arena.endpoint, arena.context, range(managed->handle, 0, managed->version),
                  4, 0, pages, &progress));
  for (i = 0; i < 4; ++i) {
    CHECK(!pages[i].marks && pages[i].domain == (i % 2 ? LOCAL : SYSTEM));
  }
  CHECK(!ag_attest_verify(&env.identity, &env.expected, challenge.nonce, &evidence, &claims));
  CHECK(claims.sequence == 1 && claims.slice == 1 && claims.uid == 101);
  CHECK(!claims.administrator && claims.owner_uid == 101 && claims.contexts == 1);
  CHECK(claims.context == arena.context && claims.revision == 2 && !claims.resets);
  CHECK(claims.count == 4 && !memcmp(claims.objects, env.expected.objects, sizeof(claims.objects)));
  CHECK(!memcmp(&claims.reservation, &env.expected.minimum, sizeof(claims.reservation)));
  CHECK(!memcmp(&claims.resources, &layout.slices[1].resources, sizeof(claims.resources)));
  CHECK(!memcmp(&claims.identity, &env.identity, sizeof(claims.identity)));
  CHECK(!memcmp(claims.report_data, env.expected.report_data, sizeof(claims.report_data)));
  CHECK(!memcmp(claims.nonce, challenge.nonce, sizeof(claims.nonce)));

  // Moving committed pages after sealing preserves both bytes and versions.
  CHECK(!ag_prefetch(&arena.endpoint, arena.context, range(managed->handle, 0, managed->version),
                     managed->bytes, SYSTEM, &progress));
  CHECK(ag_discard(&arena.endpoint, arena.context, range(managed->handle, 0, managed->version),
                   PAGE, &progress) == -EACCES);
  challenge = request(&env.expected);
  evidence = collect(&env, &challenge);
  CHECK(!ag_attest_verify(&env.identity, &env.expected, challenge.nonce, &evidence, &claims));
  CHECK(!ag_attest_discover(&arena.endpoint, &info));
  CHECK(info.issued == 2 && claims.sequence == 2);
  end_subject(env);
}

static void padding(void) {
  __u8 data[2 * PAGE] = {0};
  __u8 expected[32];
  __u8 measured[32];
  size_t i;

  CHECK(ag_attest_measure(data, 0, PAGE, measured) == -EINVAL);
  CHECK(ag_attest_measure(data, 1, 0, measured) == -EINVAL);
  CHECK(ag_attest_measure(NULL, 1, PAGE, measured) == -EINVAL);
  CHECK(ag_attest_measure(data, 1, PAGE, NULL) == -EINVAL);
  CHECK(ag_attest_measure(data, 1, PAGE + 1, measured) == -EINVAL);
  CHECK(ag_attest_measure(data, 1, PAGE - 1, measured) == -EINVAL);
  CHECK(ag_attest_measure(data, PAGE, 2 * PAGE, measured) == -EINVAL);
  CHECK(ag_attest_measure(data, SIZE_MAX, SIZE_MAX, measured) == -EINVAL);
  for (i = 1; i <= sizeof(data); ++i) {
    size_t padded = (i + PAGE - 1) / PAGE * PAGE;

    data[i - 1] = i * 11;
    hash(data, i, expected);
    CHECK(!ag_attest_measure(data, i, i, measured));
    CHECK(!memcmp(measured, expected, sizeof(expected)));
    hash(data, padded, expected);
    CHECK(!ag_attest_measure(data, i, padded, measured));
    CHECK(!memcmp(measured, expected, sizeof(expected)));
  }
}

static void invalid_policy(void) {
  struct subject env = open_subject();
  struct drm_aigpu_challenge original;
  struct drm_aigpu_challenge result;
  struct ag_expectation expected;
  const __u8 zero[32] = {0};

  populate(&env);
  original = request(&env.expected);
  result = original;
  CHECK(ag_attest_challenge(NULL, original.nonce, &result) == -EINVAL);
  CHECK(ag_attest_challenge(&env.expected, NULL, &result) == -EINVAL);
  CHECK(ag_attest_challenge(&env.expected, original.nonce, NULL) == -EINVAL);
  CHECK(ag_attest_challenge(&env.expected, zero, &result) == -EINVAL);
  CHECK(!memcmp(&result, &original, sizeof(result)));
#define REJECT(field, value) do { \
  expected = env.expected; \
  expected.field = (value); \
  CHECK(ag_attest_challenge(&expected, original.nonce, &result) == -EINVAL); \
  CHECK(!memcmp(&result, &original, sizeof(result))); \
} while (0)
  REJECT(context, 0);
  REJECT(revision, 0);
  REJECT(uid, DRM_AIGPU_PUBLIC);
  REJECT(slice, DRM_AIGPU_MAX_SLICES);
  REJECT(minimum.local_bytes, PAGE + 1);
  REJECT(minimum.system_bytes, 7);
  REJECT(requirements, 0x10);
  REJECT(count, 5);
  REJECT(count, 3);
  REJECT(objects[2].role, env.expected.objects[1].role - 1);
  REJECT(objects[2].role, env.expected.objects[1].role);
  REJECT(objects[3].handle, env.expected.objects[0].handle);
  REJECT(objects[0].handle, 0);
  REJECT(objects[0].version, 0);
  REJECT(objects[1].bytes, 1);
  REJECT(objects[1].domain, UINT32_MAX);
#undef REJECT
  end_subject(env);
}

static void binding(void) {
  struct subject env = open_subject();
  struct subject other = open_subject();
  struct drm_aigpu_challenge challenge;
  struct drm_aigpu_evidence evidence;
  struct drm_aigpu_identity identity;
  struct ag_expectation expected;
  struct ag_claims sentinel;
  struct ag_claims out;
  __u8 nonce[32];

  populate(&env);
  challenge = request(&env.expected);
  evidence = collect(&env, &challenge);
  memset(&sentinel, 0x75, sizeof(sentinel));
  out = sentinel;
  CHECK(ag_attest_verify(NULL, &env.expected, challenge.nonce, &evidence, &out) == -EINVAL);
  CHECK(ag_attest_verify(&env.identity, &env.expected, challenge.nonce, &evidence, NULL) == -EINVAL);
  CHECK(ag_attest_verify(&env.identity, &env.expected, challenge.nonce, NULL, &out) == -EINVAL);
  CHECK(ag_attest_verify(&env.identity, NULL, challenge.nonce, &evidence, &out) == -EINVAL);
  CHECK(ag_attest_verify(&env.identity, &env.expected, NULL, &evidence, &out) == -EINVAL);
  CHECK(ag_attest_verify(&other.identity, &env.expected, challenge.nonce, &evidence, &out)
        == -EKEYREJECTED);
  identity = env.identity;
  ++identity.security_version;
  CHECK(ag_attest_verify(&identity, &env.expected, challenge.nonce, &evidence, &out) == -EKEYREJECTED);
  identity = env.identity;
  identity.manifest[0] ^= 1;
  CHECK(ag_attest_verify(&identity, &env.expected, challenge.nonce, &evidence, &out) == -EKEYREJECTED);
  identity.provider = UINT32_MAX;
  CHECK(ag_attest_verify(&identity, &env.expected, challenge.nonce, &evidence, &out) == -EPROTONOSUPPORT);
  memcpy(nonce, challenge.nonce, sizeof(nonce));
  nonce[15] ^= 4;
  CHECK(ag_attest_verify(&env.identity, &env.expected, nonce, &evidence, &out) == -ESTALE);
  CHECK(!memcmp(&out, &sentinel, sizeof(out)));

#define REJECT(field, value, reason) do { \
  expected = env.expected; \
  expected.field = (value); \
  CHECK(ag_attest_verify(&env.identity, &expected, challenge.nonce, &evidence, &out) == -(reason)); \
  CHECK(!memcmp(&out, &sentinel, sizeof(out))); \
} while (0)
  REJECT(context, 55, ESTALE);
  REJECT(revision, 17, ESTALE);
  REJECT(uid, 555, EACCES);
  REJECT(slice, 0, EACCES);
  REJECT(minimum.local_bytes, 33 * PAGE, EACCES);
  REJECT(minimum.system_bytes, 65 * PAGE, EACCES);
  REJECT(minimum.queues, 0x100, EACCES);
  REJECT(report_data[63], env.expected.report_data[63] ^ 1, ESTALE);
  REJECT(objects[2].version, 1, ESTALE);
  REJECT(objects[2].role, 19, ESTALE);
  REJECT(objects[2].handle, UINT64_MAX, ESTALE);
  REJECT(objects[2].bytes, PAGE, EACCES);
  REJECT(objects[2].domain, LOCAL, EACCES);
  REJECT(objects[2].digest[31], env.expected.objects[2].digest[31] ^ 1, EACCES);
#undef REJECT
  expected = env.expected;
  expected.minimum.local_bytes = 0;
  expected.minimum.system_bytes = PAGE;
  expected.minimum.queues = 0x4000;
  CHECK(!ag_attest_verify(&env.identity, &expected, challenge.nonce, &evidence, &out));
  end_subject(other);
  end_subject(env);
}

static void principals(void) {
  struct subject env = open_subject();
  struct drm_aigpu_context other = create(2, 1, 0x0100);
  struct drm_aigpu_challenge challenge = request(&env.expected);
  struct ag_endpoint admin = bind_client(env.admin);
  struct drm_aigpu_evidence evidence;
  struct ag_claims claims;

  CHECK(!CALL(env.admin, CONTEXT, other));
  evidence = collect(&env, &challenge);
  CHECK(ag_attest_verify(&env.identity, &env.expected, challenge.nonce, &evidence, &claims) == -EACCES);
  env.expected.requirements &= ~AG_ATTEST_SOLE_CONTEXT;
  CHECK(!ag_attest_verify(&env.identity, &env.expected, challenge.nonce, &evidence, &claims));
  CHECK(claims.contexts == 2 && !claims.administrator && claims.owner_uid == claims.uid);
  env.expected.context = other.handle;
  env.expected.uid = 0;
  env.expected.minimum = other.reservation;
  challenge = request(&env.expected);
  CHECK(!ag_attest_collect(&admin, &challenge, &evidence));
  CHECK(ag_attest_verify(&env.identity, &env.expected, challenge.nonce, &evidence, &claims) == -EACCES);
  env.expected.requirements = AG_ATTEST_NONADMIN;
  CHECK(ag_attest_verify(&env.identity, &env.expected, challenge.nonce, &evidence, &claims) == -EACCES);
  env.expected.requirements = AG_ATTEST_PRIVATE_SLICE;
  CHECK(ag_attest_verify(&env.identity, &env.expected, challenge.nonce, &evidence, &claims) == -EACCES);
  env.expected.requirements = 0;
  CHECK(!ag_attest_verify(&env.identity, &env.expected, challenge.nonce, &evidence, &claims));
  CHECK(claims.administrator && claims.uid == 0 && claims.owner_uid == 101);
  end_subject(env);
}

int main(void) {
  measurements();
  padding();
  invalid_policy();
  binding();
  principals();
  return pass("software evidence verifier policy");
}
