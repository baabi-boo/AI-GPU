// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_B2_DRM_IMAGE_H
#define AIGPU_B2_DRM_IMAGE_H

#include <aigpu/drm_program.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef aigpuHandle aigpuDrmImage;
typedef aigpuHandle aigpuDrmDelta;
typedef aigpuHandle aigpuDrmRestored;
typedef aigpuHandle aigpuDrmJournal;
typedef aigpuHandle aigpuDrmLog;
typedef aigpuHandle aigpuDrmRecord;

enum {
  AIGPU_TYPE_DRM_IMAGE = 112,
  AIGPU_TYPE_DRM_DELTA = 113,
  AIGPU_TYPE_DRM_RESTORED = 114,
  AIGPU_TYPE_DRM_JOURNAL = 115,
  AIGPU_TYPE_DRM_LOG = 116,
  AIGPU_TYPE_DRM_RECORD = 117
};

enum {
  AIGPU_DRM_EXACT,
  AIGPU_DRM_SYSTEM_ONLY,
  AIGPU_DRM_COLD
};

#define AIGPU_DRM_NAME_CAPACITY 64U

typedef struct {
  char name[AIGPU_DRM_NAME_CAPACITY];
  aigpuDrmRegion region;
  uint64_t expected;
} aigpuDrmBinding;

typedef struct {
  size_t storage_bytes;
  size_t encoded_bytes;
  size_t bindings;
} aigpuDrmImageLimits;

typedef struct {
  uint32_t storage;
  uint32_t policy;
  uint32_t readback;
  const aigpuDrmWindow* relocate;
} aigpuDrmRestoreOptions;

typedef struct {
  uint32_t checksum;
  size_t archive_bytes;
  size_t bindings;
  size_t mappings;
  size_t objects;
  size_t pages;
  size_t logical_bytes;
  size_t storage_bytes;
  size_t virtual_bytes;
  size_t system_bytes;
  size_t local_bytes;
  size_t managed_bytes;
  size_t saved_bytes;
  size_t saved_encoded_bytes;
  size_t absent_bytes;
  size_t encoded_bytes;
  size_t retained_bytes;
} aigpuDrmImageInfo;

typedef struct {
  char name[AIGPU_DRM_NAME_CAPACITY];
  size_t object;
  size_t offset;
  size_t bytes;
  uint64_t address;
  aigpuAccess mode;
} aigpuDrmImageView;

typedef struct {
  uint32_t domain;
  uint32_t sealed;
  size_t logical_bytes;
  size_t storage_bytes;
  size_t pages;
} aigpuDrmImageObject;

typedef struct {
  uint32_t location;
  struct drm_aigpu_advice advice;
  size_t encoded_bytes;
} aigpuDrmImagePage;

typedef struct {
  uint32_t base_checksum;
  uint32_t result_checksum;
  size_t archive_bytes;
  size_t modified_pages;
  size_t content_changed;
  size_t placement_changed;
  size_t advice_changed;
  size_t encoded_bytes;
} aigpuDrmDeltaInfo;

typedef struct {
  size_t bytes;
  size_t entries;
  size_t max_deltas;
  aigpuDrmImageLimits image;
} aigpuDrmRetention;

typedef struct {
  uint64_t number;
  uint64_t dependency;
  uint32_t checksum;
  size_t bytes;
  size_t expanded_bytes;
  size_t depth;
} aigpuDrmRevision;

typedef struct {
  uint64_t latest;
  size_t retained_bytes;
  size_t entries;
} aigpuDrmLogInfo;

// Names are NUL-terminated ASCII. Include at least one whole view of
// each object. A nonzero expected field guards the object version.
// NULL limits, options or retention select the corresponding defaults.
aigpuResult aigpuDrmImageLimitsInit(aigpuDrmImageLimits* limits);
aigpuResult aigpuDrmRestoreOptionsInit(aigpuDrmRestoreOptions* options);
aigpuResult aigpuDrmImageCreate(aigpuDrmLease lease, size_t count, const aigpuDrmBinding* bindings,
                                const aigpuDrmImageLimits* limits, aigpuDrmImage* image);
aigpuResult aigpuDrmImageGet(aigpuDrmImage image, uint32_t storage, aigpuDrmImageInfo* info);
aigpuResult aigpuDrmImageViewAt(aigpuDrmImage image, size_t index, aigpuDrmImageView* view);
aigpuResult aigpuDrmImageObjectAt(aigpuDrmImage image, size_t index, aigpuDrmImageObject* object);
aigpuResult aigpuDrmImagePageAt(aigpuDrmImage image, size_t object, size_t index, aigpuDrmImagePage* page);
aigpuResult aigpuDrmImageRead(aigpuDrmImage image, const char* name, size_t offset,
                              void* destination, size_t bytes);

// Pass NULL and zero capacity for a size query. Buffers use the
// portable checkpoint format. CRC-32 only detects accidental damage.
aigpuResult aigpuDrmImageEncode(aigpuDrmImage image, void* data, size_t capacity, size_t* bytes);
aigpuResult aigpuDrmImageDecode(const void* data, size_t bytes, const aigpuDrmImageLimits* limits,
                                aigpuDrmImage* image);
aigpuResult aigpuDrmDeltaCreate(aigpuDrmImage base, aigpuDrmImage target, aigpuDrmDelta* delta);
aigpuResult aigpuDrmDeltaGet(aigpuDrmDelta delta, aigpuDrmDeltaInfo* info);
aigpuResult aigpuDrmDeltaEncode(aigpuDrmDelta delta, void* data, size_t capacity, size_t* bytes);
aigpuResult aigpuDrmDeltaDecode(const void* data, size_t bytes, const aigpuDrmImageLimits* limits,
                                aigpuDrmDelta* delta);
aigpuResult aigpuDrmDeltaApply(aigpuDrmImage base, aigpuDrmDelta delta, const aigpuDrmImageLimits* limits,
                               aigpuDrmImage* image);

// Restoration always acquires a fresh context. Extracted lease and
// region handles may outlive the restored group.
aigpuResult aigpuDrmImageRestore(aigpuDrmImage image, aigpuDrmFile file,
                                 const struct ag_placement* placement, const aigpuDrmRestoreOptions* options,
                                 aigpuDrmRestored* restored);
aigpuResult aigpuDrmRestoredLease(aigpuDrmRestored restored, aigpuDrmLease* lease);
aigpuResult aigpuDrmRestoredRegion(aigpuDrmRestored restored, const char* name, aigpuDrmRegion* region);

// An expected pointer compares the latest revision, including zero for
// an empty journal. A NULL pointer disables this comparison. Reading,
// exporting or compacting revision zero selects the latest revision.
// Log snapshots and exported records survive concurrent pruning.
aigpuResult aigpuDrmRetentionInit(aigpuDrmRetention* retention);
aigpuResult aigpuDrmJournalCreate(const aigpuDrmRetention* retention, aigpuDrmJournal* journal);
aigpuResult aigpuDrmJournalAppend(aigpuDrmJournal journal, aigpuDrmImage image,
                                  const uint64_t* expected, aigpuDrmRevision* revision);
aigpuResult aigpuDrmJournalApply(aigpuDrmJournal journal, aigpuDrmDelta delta,
                                 uint64_t expected, aigpuDrmRevision* revision);
aigpuResult aigpuDrmJournalCompact(aigpuDrmJournal journal, uint64_t revision);
aigpuResult aigpuDrmJournalRead(aigpuDrmJournal journal, uint64_t revision, aigpuDrmImage* image);
aigpuResult aigpuDrmJournalLog(aigpuDrmJournal journal, aigpuDrmLog* log);
aigpuResult aigpuDrmLogGet(aigpuDrmLog log, aigpuDrmLogInfo* info);
aigpuResult aigpuDrmLogAt(aigpuDrmLog log, size_t index, aigpuDrmRevision* revision);
aigpuResult aigpuDrmJournalRecord(aigpuDrmJournal journal, uint64_t revision, aigpuDrmRecord* record);
aigpuResult aigpuDrmRecordGet(aigpuDrmRecord record, aigpuDrmRevision* revision);
aigpuResult aigpuDrmRecordEncode(aigpuDrmRecord record, void* data, size_t capacity, size_t* bytes);
aigpuResult aigpuDrmCommandCapture(aigpuDrmBridge bridge, aigpuDrmJournal journal, size_t count,
                                   const aigpuDrmBinding* bindings, const uint64_t* expected,
                                   aigpuCommand* command);

#ifdef __cplusplus
}
#endif
#endif
