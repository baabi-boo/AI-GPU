// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"
#include "../../../../sw/driver/aigpu_drm/attest/format.h"

static __u64 integer(const __u8 *p, size_t nbytes) {
  __u64 value = 0;

  while (nbytes) {
    value = (value << 8) | p[--nbytes];
  }
  return value;
}

static void independent(const struct subject *env, const struct drm_aigpu_challenge *challenge,
                        const struct drm_aigpu_evidence *evidence) {
  const struct drm_aigpu_identity *identity = &env->identity;
  const __u8 *p = evidence->payload;
  EVP_PKEY *public_key;
  EVP_MD_CTX *verify;
  struct ag_snapshot snapshot;
  unsigned int i;

  CHECK(!ag_snapshot_read(&env->user.endpoint, &snapshot));
  CHECK(!memcmp(p, "AIGPUSW1", 8) && integer(p + 8, 4) == 1 && integer(p + 12, 4) == 608);
  CHECK(integer(p + 16, 4) == 1 && integer(p + 20, 4) == 1);
  CHECK(integer(p + 24, 4) == 1 && integer(p + 28, 4) == 7);
  CHECK(!memcmp(p + 32, identity->instance, 16));
  CHECK(!memcmp(p + 48, identity->public_key, 32));
  CHECK(!memcmp(p + 80, identity->manifest, 32));
  CHECK(integer(p + 112, 8) == 1 && integer(p + 120, 8) == env->user.context);
  CHECK(integer(p + 128, 8) == 2 && integer(p + 136, 4) == 1);
  CHECK(integer(p + 140, 4) == 101 && integer(p + 144, 4) == 101);
  CHECK(integer(p + 148, 4) == 0 && integer(p + 152, 4) == 1 && integer(p + 156, 4) == 4);
  CHECK(integer(p + 160, 8) == 0 && integer(p + 168, 8) == snapshot.device.capabilities);
  CHECK(integer(p + 176, 8) == 4 && integer(p + 184, 8) == 2 && integer(p + 192, 8) == 2);
  CHECK(integer(p + 200, 8) == 0xff00 && integer(p + 208, 8) == 1ULL << 30);
  CHECK(integer(p + 216, 8) == 1ULL << 29 && integer(p + 224, 8) == 0x5200);
  CHECK(integer(p + 232, 8) == 32 * PAGE && integer(p + 240, 8) == 64 * PAGE);
  CHECK(!memcmp(p + 248, challenge->nonce, 32));
  CHECK(!memcmp(p + 280, env->expected.report_data, 64));
  for (i = 0; i < 4; ++i) {
    const struct ag_measurement *wanted = &env->expected.objects[i];
    const __u8 *entry = p + 344 + i * 64;

    CHECK(integer(entry, 8) == wanted->handle && integer(entry + 8, 8) == wanted->version);
    CHECK(integer(entry + 16, 8) == wanted->bytes && integer(entry + 24, 4) == wanted->domain);
    CHECK(integer(entry + 28, 4) == wanted->role && !memcmp(entry + 32, wanted->digest, 32));
  }
  CHECK(!integer(p + 600, 8));
  public_key = EVP_PKEY_new_raw_public_key(EVP_PKEY_ED25519, NULL, identity->public_key, 32);
  CHECK(public_key != NULL);
  verify = EVP_MD_CTX_new();
  CHECK(verify != NULL);
  CHECK(EVP_DigestVerifyInit(verify, NULL, NULL, NULL, public_key) == 1);
  CHECK(EVP_DigestVerify(verify, evidence->signature, 64, evidence->payload, 608) == 1);
  EVP_MD_CTX_free(verify);
  EVP_PKEY_free(public_key);
}

static void test_integrity(void) {
  struct subject env = open_subject();
  struct drm_aigpu_challenge challenge;
  struct drm_aigpu_evidence evidence;
  struct ag_claims output;
  struct ag_claims original;
  unsigned int i;

  populate(&env);
  challenge = request(&env.expected);
  evidence = collect(&env, &challenge);
  independent(&env, &challenge, &evidence);
  memset(&original, 0x53, sizeof(original));
  output = original;
  for (i = 0; i < sizeof(evidence); ++i) {
    struct drm_aigpu_evidence corrupted = evidence;

    ((__u8 *)&corrupted)[i] ^= 1;
    CHECK(ag_attest_verify(&env.identity, &env.expected, challenge.nonce, &corrupted, &output)
          == -EKEYREJECTED);
    CHECK(!memcmp(&original, &output, sizeof(output)));
  }
  CHECK(!ag_attest_verify(&env.identity, &env.expected, challenge.nonce, &evidence, &output));
  end_subject(env);
}

static void test_structure(void) {
  struct subject env = open_subject();
  struct drm_aigpu_challenge challenge;
  struct drm_aigpu_evidence evidence;
  struct ag_claims claims;
  struct ag_claims invalid;
  __u8 payload[608];

  populate(&env);
  challenge = request(&env.expected);
  evidence = collect(&env, &challenge);
  CHECK(!ag_decode_claims(evidence.payload, &claims));
  CHECK(!ag_encode_claims(&claims, payload));
  CHECK(!memcmp(payload, evidence.payload, sizeof(payload)));
  CHECK(ag_encode_claims(NULL, payload) == -EINVAL);
  CHECK(ag_decode_claims(NULL, &claims) == -EINVAL);
  payload[7] = 0;
  CHECK(ag_decode_claims(payload, &claims) == -EPROTONOSUPPORT);
  memcpy(payload, evidence.payload, sizeof(payload));
  payload[607] = 1;
  CHECK(ag_decode_claims(payload, &claims) == -EPROTO);

#define REJECT(field, value) do { \
  invalid = claims; \
  invalid.field = (value); \
  CHECK(ag_encode_claims(&invalid, payload) == -EPROTO); \
} while (0)
  REJECT(sequence, 0);
  REJECT(identity.security_version, 0);
  REJECT(identity.signature, 2);
  REJECT(identity.provider, 0);
  REJECT(identity.digest, 0);
  REJECT(owner_uid, 102);
  REJECT(administrator, 2);
  REJECT(contexts, 0);
  REJECT(contexts, 7);
  REJECT(count, 5);
  REJECT(count, 1);
  REJECT(resources.cache_banks, 0);
  REJECT(reservation.queues, 0x10000);
  REJECT(reservation.local_bytes, PAGE);
  REJECT(reservation.system_bytes, 0);
  REJECT(reservation.local_bytes, claims.resources.local_bytes + PAGE);
  REJECT(objects[0].bytes, 1);
  REJECT(objects[1].domain, 0);
  REJECT(objects[1].handle, claims.objects[0].handle);
  REJECT(objects[2].role, claims.objects[1].role);
  REJECT(objects[3].bytes, 94 * PAGE);
  REJECT(capabilities, claims.capabilities & ~DRM_AIGPU_CAP_MOCK);
  REJECT(capabilities, claims.capabilities & ~DRM_AIGPU_CAP_MANAGED);
  REJECT(capabilities, claims.capabilities & ~DRM_AIGPU_CAP_LOCAL_MODEL);
#undef REJECT
  invalid = claims;
  invalid.objects[2].bytes = UINT64_MAX - PAGE + 1;
  CHECK(ag_claims_valid(&invalid) == -EPROTO);
  invalid = claims;
  invalid.reservation.local_bytes = 4 * PAGE;
  invalid.reservation.system_bytes = 6 * PAGE;
  CHECK(!ag_claims_valid(&invalid));
  invalid.reservation.system_bytes -= PAGE;
  CHECK(ag_claims_valid(&invalid) == -EPROTO);
  end_subject(env);
}

struct transport {
  struct ag_endpoint real;
  unsigned int mode;
};

static int alter(void *opaque, unsigned int command, void *payload, size_t bytes) {
  struct transport *route = opaque;
  int rc = route->real.request(route->real.opaque, command, payload, bytes);

  if (rc) {
    return rc;
  }
  if (command == DRM_IOCTL_AIGPU_ATTEST_INFO) {
    struct drm_aigpu_attest_info *info = payload;

    info->identity.provider = 2;
  } else if (command == DRM_IOCTL_AIGPU_ATTEST) {
    struct drm_aigpu_attest *request = payload;

    switch (route->mode) {
    case 0:
      request->header.version = 2;
      break;
    case 1:
      request->challenge.context++;
      break;
    case 2:
      request->evidence.payload[0] ^= 1;
      break;
    case 3:
      request->evidence.payload[248] ^= 1;
      break;
    case 4:
      request->evidence.payload[280] ^= 1;
      break;
    case 5:
      request->evidence.payload[344] ^= 0x20;
      break;
    default:
      request->evidence.signature[0] ^= 1;
      break;
    }
  }
  return 0;
}

static void test_transport(void) {
  struct subject env = open_subject();
  struct transport route = {env.user.endpoint, 0};
  struct ag_endpoint channel = {&route, alter};
  struct drm_aigpu_attest_info info;
  struct drm_aigpu_challenge challenge;
  struct drm_aigpu_evidence output;
  struct drm_aigpu_evidence original;
  struct ag_claims claims;

  populate(&env);
  challenge = request(&env.expected);
  CHECK(ag_attest_discover(&channel, &info) == -EPROTO);
  memset(&original, 0x73, sizeof(original));
  output = original;
  for (route.mode = 0; route.mode < 6; ++route.mode) {
    CHECK(ag_attest_collect(&channel, &challenge, &output) == -EPROTO);
    CHECK(!memcmp(&original, &output, sizeof(original)));
  }
  // Only verification against the independently pinned identity
  // authenticates a structurally valid response.
  CHECK(!ag_attest_collect(&channel, &challenge, &output));
  CHECK(ag_attest_verify(&env.identity, &env.expected, challenge.nonce, &output, &claims)
        == -EKEYREJECTED);
  CHECK(!ag_attest_discover(&env.user.endpoint, &info));
  CHECK(info.issued == 7);
  end_subject(env);
}

int main(void) {
  test_integrity();
  test_structure();
  test_transport();
  return pass("software evidence wire and transport");
}
