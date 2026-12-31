// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"
#include "../../../../sw/driver/aigpu_drm/attest/internal.h"
#include "../../../../sw/driver/aigpu_drm/mock/internal.h"

static void disabled(void) {
  struct ag_mock_device *device = probe();
  struct ag_mock_file *file = client(device, 200, 1);
  struct ag_endpoint endpoint = bind_client(file);
  struct drm_aigpu_attest_info info;
  struct drm_aigpu_attest quote;
  struct drm_aigpu_identity identity;
  struct ag_snapshot snapshot;

  CHECK(!ag_snapshot_read(&endpoint, &snapshot));
  CHECK(!(snapshot.device.capabilities & DRM_AIGPU_CAP_MOCK_ATTEST));
  CHECK(ag_attest_discover(&endpoint, &info) == -EOPNOTSUPP);
  INIT(quote);
  CHECK(CALL(file, ATTEST, quote) == -EOPNOTSUPP);
  CHECK(ag_mock_attest_enable(device, 1, MANIFEST, sizeof(MANIFEST), &identity) == -EBUSY);
  CHECK(!ag_mock_close(file));
  CHECK(ag_mock_attest_enable(device, 1, MANIFEST, sizeof(MANIFEST), &identity) == -EBUSY);
  CHECK(!ag_mock_unplug(device));
  CHECK(ag_mock_attest_enable(device, 1, MANIFEST, sizeof(MANIFEST), &identity) == -ENODEV);
  CHECK(!ag_mock_destroy(device));

  // Exercise the shared command handlers without the mock capability.
  device = probe();
  device->core.capabilities &= ~DRM_AIGPU_CAP_MOCK;
  CHECK(ag_mock_attest_enable(device, 1, MANIFEST, sizeof(MANIFEST), &identity) == -EOPNOTSUPP);
  file = client(device, 0, 1);
  endpoint = bind_client(file);
  CHECK(ag_attest_discover(&endpoint, &info) == -EOPNOTSUPP);
  CHECK(CALL(file, ATTEST, quote) == -EOPNOTSUPP);
  CHECK(!ag_mock_close(file));
  CHECK(!ag_mock_destroy(device));
}

static void enrollment(void) {
  struct ag_mock_device *device = probe();
  struct ag_mock_file *file;
  struct ag_endpoint endpoint;
  struct drm_aigpu_attest_info info;
  struct drm_aigpu_identity identity;
  struct drm_aigpu_identity second;
  struct ag_snapshot snapshot;
  __u8 digest[32];

  CHECK(ag_mock_attest_enable(NULL, 1, "x", 1, &identity) == -EINVAL);
  CHECK(ag_mock_attest_enable(device, 0, "x", 1, &identity) == -EINVAL);
  CHECK(ag_mock_attest_enable(device, 1, NULL, 1, &identity) == -EINVAL);
  CHECK(ag_mock_attest_enable(device, 1, "x", 0, &identity) == -EINVAL);
  CHECK(ag_mock_attest_enable(device, 1, "x", 1, NULL) == -EINVAL);
  CHECK(!ag_mock_attest_enable(device, 7, MANIFEST, sizeof(MANIFEST), &identity));
  CHECK(ag_mock_attest_enable(device, 7, MANIFEST, sizeof(MANIFEST), &second) == -EBUSY);
  CHECK(!ag_mock_audit(device));
  CHECK(identity.provider == DRM_AIGPU_PROVIDER_MOCK && identity.security_version == 7);
  CHECK(identity.signature == DRM_AIGPU_SIGN_ED25519 && identity.digest == DRM_AIGPU_DIGEST_SHA256);
  hash(MANIFEST, sizeof(MANIFEST), digest);
  CHECK(!memcmp(digest, identity.manifest, sizeof(digest)));

  file = client(device, 17, 0);
  endpoint = bind_client(file);
  CHECK(ag_mock_destroy(device) == -EBUSY);
  CHECK(!ag_snapshot_read(&endpoint, &snapshot));
  CHECK(snapshot.device.capabilities & DRM_AIGPU_CAP_MOCK_ATTEST);
  CHECK(ag_attest_discover(NULL, &info) == -EINVAL);
  CHECK(ag_attest_discover(&endpoint, NULL) == -EINVAL);
  CHECK(!ag_attest_discover(&endpoint, &info));
  CHECK(!memcmp(&identity, &info.identity, sizeof(identity)) && info.issued == 0);
  info.reserved[1] = 10;
  CHECK(CALL(file, ATTEST_INFO, info) == -EINVAL);
  CHECK(!ag_mock_close(file));
  CHECK(!ag_mock_destroy(device));

  device = probe();
  CHECK(!ag_mock_attest_enable(device, 7, MANIFEST, sizeof(MANIFEST), &second));
  CHECK(memcmp(second.instance, identity.instance, sizeof(second.instance)));
  CHECK(memcmp(second.public_key, identity.public_key, sizeof(second.public_key)));
  CHECK(!memcmp(second.manifest, identity.manifest, sizeof(second.manifest)));
  CHECK(!ag_mock_destroy(device));
}

static void invalid_requests(void) {
  struct subject env = open_subject();
  struct drm_aigpu_challenge challenge = request(&env.expected);
  struct drm_aigpu_attest quote;
  struct drm_aigpu_attest_info info;
  struct ag_attester *provider = env.user.device->core.attester;

  INIT(quote);
  quote.challenge = challenge;
  CHECK(ag_mock_ioctl(env.user.file, DRM_IOCTL_AIGPU_ATTEST, &quote, sizeof(quote) - 1) == -EINVAL);
  CHECK(ag_mock_ioctl(env.user.file, DRM_IOCTL_AIGPU_ATTEST ^ 0x10000, &quote, sizeof(quote)) == -ENOTTY);
  quote.header.flags = 1;
  CHECK(CALL(env.user.file, ATTEST, quote) == -EINVAL);
  quote.header.flags = 0;
  quote.header.version++;
  CHECK(CALL(env.user.file, ATTEST, quote) == -EPROTONOSUPPORT);
  quote.header.version--;
  quote.challenge.reserved = 1;
  CHECK(CALL(env.user.file, ATTEST, quote) == -EINVAL);
  quote.challenge = challenge;
  ++quote.challenge.revision;
  CHECK(CALL(env.user.file, ATTEST, quote) == -ESTALE);
  quote.challenge = challenge;
  ++quote.challenge.context;
  CHECK(CALL(env.user.file, ATTEST, quote) == -ENOENT);
  quote.challenge = challenge;
  CHECK(CALL(env.admin, ATTEST, quote) == -ENOENT);
  quote.challenge.objects[0] = (struct drm_aigpu_subject){1, 1, 1, 0};
  CHECK(CALL(env.user.file, ATTEST, quote) == -EINVAL);
  quote.challenge.count = 1;
  CHECK(CALL(env.user.file, ATTEST, quote) == -ENOENT);
  quote.challenge.objects[0].reserved = 1;
  CHECK(CALL(env.user.file, ATTEST, quote) == -EINVAL);
  quote.challenge.objects[0].reserved = 0;
  quote.challenge.count = 2;
  quote.challenge.objects[1] = (struct drm_aigpu_subject){2, 1, 1, 0};
  CHECK(CALL(env.user.file, ATTEST, quote) == -EINVAL);
  quote.challenge.objects[1] = (struct drm_aigpu_subject){1, 1, 2, 0};
  CHECK(CALL(env.user.file, ATTEST, quote) == -EINVAL);
  quote.challenge = challenge;
  memset(quote.challenge.nonce, 0, sizeof(quote.challenge.nonce));
  CHECK(CALL(env.user.file, ATTEST, quote) == -EINVAL);
  CHECK(!ag_attest_discover(&env.user.endpoint, &info));
  CHECK(info.issued == 0);

  // End-of-range and audit states cannot be reached in short tests.
  quote.challenge = challenge;
  provider->issued = UINT64_MAX - 1;
  CHECK(!CALL(env.user.file, ATTEST, quote));
  CHECK(provider->issued == UINT64_MAX);
  CHECK(CALL(env.user.file, ATTEST, quote) == -EOVERFLOW);
  provider->identity.security_version = 0;
  CHECK(ag_mock_audit(env.user.device) == -EUCLEAN);
  CHECK(CALL(env.user.file, ATTEST, quote) == -EUCLEAN);
  provider->identity = env.identity;
  env.user.device->core.capabilities &= ~DRM_AIGPU_CAP_MOCK_ATTEST;
  CHECK(ag_mock_audit(env.user.device) == -EUCLEAN);
  env.user.device->core.capabilities |= DRM_AIGPU_CAP_MOCK_ATTEST;
  end_subject(env);
}

static void object_states(void) {
  struct subject env = open_subject();
  struct arena arena = env.user;
  struct drm_aigpu_challenge challenge = request(&env.expected);
  struct drm_aigpu_evidence evidence;
  struct drm_aigpu_attest_info info;
  struct ag_progress progress;
  struct drm_aigpu_fault fault;
  struct ag_page_status status[2];
  __u64 object = allocate(arena, MANAGED, 2 * PAGE);
  __u64 revision = 1;
  __u8 byte;

  challenge.count = 1;
  challenge.objects[0] = (struct drm_aigpu_subject){object, 1, 1, 0};
  CHECK(ag_attest_collect(&arena.endpoint, &challenge, &evidence) == -EACCES);
  CHECK(!apply(arena, &revision, map(PAGE, PAGE, object, 0, RW)));
  CHECK(ag_buffer_seal(&arena.endpoint, arena.context, object) == -EBUSY);
  CHECK(ag_attest_collect(&arena.endpoint, &challenge, &evidence) == -EACCES);
  CHECK(!apply(arena, &revision, protect(PAGE, PAGE, READ)));
  CHECK(!ag_buffer_seal(&arena.endpoint, arena.context, object));
  CHECK(ag_attest_collect(&arena.endpoint, &challenge, &evidence) == -ENODATA);
  CHECK(!ag_prefetch(&arena.endpoint, arena.context, range(object, 0, 1), PAGE, SYSTEM, &progress));
  CHECK(ag_download(&arena.endpoint, arena.context, range(object, PAGE, 1), &byte, 1, &progress) == -EAGAIN);
  CHECK(!ag_pending_fault(&arena.endpoint, arena.context, &fault));
  CHECK(ag_attest_collect(&arena.endpoint, &challenge, &evidence) == -ENODATA);
  CHECK(!ag_resolve(&arena.endpoint, &fault, LOCAL));
  ++challenge.objects[0].version;
  CHECK(ag_attest_collect(&arena.endpoint, &challenge, &evidence) == -ESTALE);
  --challenge.objects[0].version;
  CHECK(!ag_attest_collect(&arena.endpoint, &challenge, &evidence));
  CHECK(!ag_pages(&arena.endpoint, arena.context, range(object, 0, 1), 2, 0, status, &progress));
  CHECK(!status[0].marks && !status[1].marks);
  CHECK(status[0].domain == SYSTEM && status[1].domain == LOCAL);
  CHECK(!apply(arena, &revision, unmap(PAGE, PAGE)));
  CHECK(!ag_buffer_delete(&arena.endpoint, arena.context, object));
  CHECK(ag_attest_collect(&arena.endpoint, &challenge, &evidence) == -ENOENT);
  CHECK(!ag_attest_discover(&arena.endpoint, &info));
  CHECK(info.issued == 1);
  end_subject(env);
}

static void lifecycle(void) {
  struct subject env = open_subject();
  struct arena arena = env.user;
  struct drm_aigpu_challenge challenge = request(&env.expected);
  struct drm_aigpu_slice slice;
  struct drm_aigpu_evidence evidence;
  struct drm_aigpu_attest_info info;
  struct drm_aigpu_context context = create(2, 1, 0x5200);
  struct ag_claims claims;

  INIT(slice);
  slice.revision = 2;
  slice.index = 1;
  slice.operation = DRM_AIGPU_SLICE_DRAIN;
  CHECK(!CALL(env.admin, SLICE, slice));
  CHECK(ag_attest_collect(&arena.endpoint, &challenge, &evidence) == -EBUSY);
  slice.operation = DRM_AIGPU_SLICE_RESET;
  CHECK(!CALL(env.admin, SLICE, slice));
  CHECK(ag_attest_collect(&arena.endpoint, &challenge, &evidence) == -EIO);
  CHECK(!ag_release(&arena.endpoint, arena.context));
  CHECK(ag_attest_collect(&arena.endpoint, &challenge, &evidence) == -ENOENT);
  slice.operation = DRM_AIGPU_SLICE_RESUME;
  CHECK(!CALL(env.admin, SLICE, slice));
  context.reservation = env.expected.minimum;
  CHECK(!CALL(arena.file, CONTEXT, context));
  env.expected.context = context.handle;
  challenge = request(&env.expected);
  evidence = collect(&env, &challenge);
  CHECK(ag_attest_verify(&env.identity, &env.expected, challenge.nonce, &evidence, &claims) == -EACCES);
  env.expected.requirements &= ~AG_ATTEST_UNRESET;
  CHECK(!ag_attest_verify(&env.identity, &env.expected, challenge.nonce, &evidence, &claims));
  CHECK(claims.resets == 1);
  CHECK(!ag_mock_unplug(arena.device));
  CHECK(ag_attest_collect(&arena.endpoint, &challenge, &evidence) == -ENODEV);
  CHECK(ag_attest_discover(&arena.endpoint, &info) == -ENODEV);
  CHECK(!ag_mock_audit(arena.device));
  CHECK(!ag_mock_close(arena.file));
  CHECK(!ag_mock_close(env.admin));
  CHECK(!ag_mock_destroy(arena.device));
}

int main(void) {
  disabled();
  enrollment();
  invalid_requests();
  object_states();
  lifecycle();
  return pass("software evidence provider");
}
