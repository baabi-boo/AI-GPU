// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"

static void restore(aigpuDrmImage image, const uint8_t* bytes, size_t length) {
  aigpuDrmFile file = open_file();
  struct ag_placement req = request(1, 0, PAGE);
  aigpuDrmRestoreOptions options;
  OK(aigpuDrmRestoreOptionsInit(&options));
  CHECK(options.readback && !options.relocate && options.storage == AIGPU_DRM_EXACT);
  aigpuDrmRestored result = 77;
  EXPECT(AIGPU_OUT_OF_MEMORY, aigpuDrmImageRestore(image, file, &req, NULL, &result));
  CHECK(result == 77);
  options.storage = AIGPU_DRM_COLD;
  aigpuDrmWindow placement;
  OK(aigpuDrmWindowInit(&placement));
  placement.begin = 112 * PAGE;
  options.relocate = &placement;
  options.readback = 2;
  INVALID(aigpuDrmImageRestore(image, file, &req, &options, &result));
  options.readback = 1;
  OK(aigpuDrmImageRestore(image, file, &req, &options, &result));
  aigpuDrmLease lease;
  OK(aigpuDrmRestoredLease(result, &lease));
  aigpuDrmRegion view;
  INVALID(aigpuDrmRestoredRegion(result, "none", &view));
  OK(aigpuDrmRestoredRegion(result, "alias", &view));
  DROP(result);
  DROP(file);
  struct drm_aigpu_cache cache;
  OK(aigpuDrmCacheInfo(lease, &cache));
  CHECK(cache.saved_bytes == 2 * PAGE && !cache.resident_system && !cache.resident_local);
  CHECK(info(view).address == placement.begin + PAGE - 11);
  uint8_t actual[28];
  OK(aigpuDrmRegionInspect(view, actual, sizeof(actual), 0));
  CHECK(length >= PAGE + 17 && !memcmp(bytes + PAGE - 11, actual, sizeof(actual)));
  DROP(lease);
  DROP(view);
}

static void snapshots(void) {
  aigpuDrmLease lease = reserve();
  aigpuDrmRegion whole = mapped(lease, 2 * PAGE, MANAGED);
  aigpuDrmRegion part = slice(whole, PAGE - 11, 28);
  uint8_t bytes[2 * PAGE];
  random_bytes(bytes, sizeof(bytes), 7111);
  OK(aigpuDrmRegionPrefetch(whole, LOCAL));
  OK(aigpuDrmRegionWrite(whole, bytes, sizeof(bytes), 0));
  aigpuDrmBinding bindings[] = {{"input", whole, 0}, {"alias", part, 0}};
  aigpuDrmImageLimits limits;
  OK(aigpuDrmImageLimitsInit(&limits));
  CHECK(limits.bindings >= 2 && limits.storage_bytes >= sizeof(bytes));
  aigpuDrmImage base;
  OK(aigpuDrmImageCreate(lease, COUNT(bindings), bindings, &limits, &base));
  aigpuDrmImageInfo info;
  OK(aigpuDrmImageGet(base, AIGPU_DRM_EXACT, &info));
  CHECK(info.bindings == 2 && info.mappings == 1 && info.objects == 1 && info.pages == 2);
  CHECK(info.archive_bytes > sizeof(bytes) && info.local_bytes == sizeof(bytes));
  CHECK(info.storage_bytes == sizeof(bytes) && info.logical_bytes == sizeof(bytes));
  OK(aigpuDrmImageGet(base, AIGPU_DRM_SYSTEM_ONLY, &info));
  CHECK(info.system_bytes == sizeof(bytes) && !info.local_bytes);
  INVALID(aigpuDrmImageGet(base, 3, &info));
  aigpuDrmImageView view;
  OK(aigpuDrmImageViewAt(base, 0, &view));
  CHECK(!strcmp(view.name, "alias") && view.offset == PAGE - 11 && view.mode == AIGPU_READ_WRITE);
  aigpuDrmImageObject object;
  OK(aigpuDrmImageObjectAt(base, view.object, &object));
  CHECK(!object.sealed && object.domain == MANAGED && object.pages == 2);
  aigpuDrmImagePage page;
  OK(aigpuDrmImagePageAt(base, view.object, 1, &page));
  CHECK(page.location == AIGPU_DRM_RESIDENT_LOCAL && page.encoded_bytes == PAGE);
  uint8_t results[2 * PAGE];
  OK(aigpuDrmImageRead(base, "alias", 3, results, 17));
  CHECK(!memcmp(results, bytes + PAGE - 8, 17));
  RANGE(aigpuDrmImageRead(base, "alias", 3, results, 27));

  size_t length;
  OK(aigpuDrmImageEncode(base, NULL, 0, &length));
  CHECK(length == info.archive_bytes);
  uint8_t* archive = malloc(length);
  CHECK(archive != NULL);
  size_t actual;
  RANGE(aigpuDrmImageEncode(base, archive, length - 1, &actual));
  CHECK(actual == length);
  OK(aigpuDrmImageEncode(base, archive, length, &actual));
  aigpuDrmImage decoded;
  OK(aigpuDrmImageDecode(archive, length, &limits, &decoded));
  DROP(base);
  archive[0] ^= 1;
  EXPECT(AIGPU_MALFORMED_DATA, aigpuDrmImageDecode(archive, length, &limits, &base));
  free(archive);
  restore(decoded, bytes, sizeof(bytes));

  aigpuDrmRegion prefix = slice(whole, 0, PAGE);
  fill(prefix, 0x84);
  memset(bytes, 0x84, PAGE);
  aigpuDrmImage target;
  OK(aigpuDrmImageCreate(lease, 2, bindings, NULL, &target));
  aigpuDrmDelta delta;
  OK(aigpuDrmDeltaCreate(decoded, target, &delta));
  aigpuDrmDeltaInfo changes;
  OK(aigpuDrmDeltaGet(delta, &changes));
  CHECK(changes.modified_pages == 1 && changes.content_changed == 1 && !changes.placement_changed);
  CHECK(changes.base_checksum == info.checksum && changes.encoded_bytes == 256);
  OK(aigpuDrmDeltaEncode(delta, NULL, 0, &length));
  CHECK(length == changes.archive_bytes && length < sizeof(results));
  OK(aigpuDrmDeltaEncode(delta, results, sizeof(results), &length));
  DROP(delta);
  OK(aigpuDrmDeltaDecode(results, length, &limits, &delta));
  aigpuDrmImage applied;
  INVALID(aigpuDrmDeltaApply(target, delta, &limits, &applied));
  OK(aigpuDrmDeltaApply(decoded, delta, &limits, &applied));
  OK(aigpuDrmImageRead(applied, "input", 0, results, sizeof(results)));
  CHECK(!memcmp(bytes, results, sizeof(bytes)));

  memset(bindings[0].name, 'n', AIGPU_DRM_NAME_CAPACITY);
  INVALID(aigpuDrmImageCreate(lease, 2, bindings, NULL, &base));
  DROP(applied);
  DROP(delta);
  DROP(decoded);
  DROP(prefix);
  DROP(target);
  DROP(part);
  DROP(whole);
  DROP(lease);
}

int main(void) {
  snapshots();
  puts("runtime_b2 DRM C sparse image, relocation, saved aliases and incremental archives: PASS");
  return 0;
}
