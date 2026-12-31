// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_B2_H
#define AIGPU_B2_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define AIGPU_API_VERSION 1u
#define AIGPU_WAIT_FOREVER UINT64_MAX
#define AIGPU_LABEL_CAPACITY 257u
#define AIGPU_KIND_CAPACITY 32u

typedef uint32_t aigpuResult;
enum {
  AIGPU_SUCCESS = 0,
  AIGPU_PENDING = 1,
  AIGPU_TIMEOUT = 2,
  AIGPU_INVALID_ARGUMENT = 3,
  AIGPU_OUT_OF_RANGE = 4,
  AIGPU_INVALID_HANDLE = 5,
  AIGPU_WRONG_CONTEXT = 6,
  AIGPU_OUT_OF_MEMORY = 7,
  AIGPU_QUEUE_FULL = 8,
  AIGPU_BUSY = 9,
  AIGPU_CLOSED = 10,
  AIGPU_RETIRED = 11,
  AIGPU_CANCELLED = 12,
  AIGPU_DEPENDENCY_FAILED = 13,
  AIGPU_WOULD_DEADLOCK = 14,
  AIGPU_CALLBACK_FAILED = 15,
  AIGPU_NOT_SUPPORTED = 16,
  AIGPU_IO_ERROR = 17,
  AIGPU_BACKEND_ERROR = 18,
  AIGPU_MALFORMED_DATA = 19,
  AIGPU_INTERNAL_ERROR = 20,
  AIGPU_UNMAPPED = 21,
  AIGPU_ACCESS_DENIED = 22
};

// A handle owns one reference. Copying the integer does not retain it. Use
// aigpuRetain before sharing ownership across threads. Zero is invalid.
typedef uint64_t aigpuHandle;
typedef aigpuHandle aigpuContext;
typedef aigpuHandle aigpuStream;
typedef aigpuHandle aigpuBuffer;
typedef aigpuHandle aigpuTicket;
typedef aigpuHandle aigpuEvent;
typedef aigpuHandle aigpuReadback;
typedef aigpuHandle aigpuCommand;
typedef aigpuHandle aigpuCallback;
typedef aigpuHandle aigpuTrace;

typedef uint32_t aigpuObjectType;
enum {
  AIGPU_TYPE_CONTEXT = 1,
  AIGPU_TYPE_STREAM = 2,
  AIGPU_TYPE_BUFFER = 3,
  AIGPU_TYPE_TICKET = 4,
  AIGPU_TYPE_EVENT = 5,
  AIGPU_TYPE_READBACK = 6,
  AIGPU_TYPE_COMMAND = 7,
  AIGPU_TYPE_CALLBACK = 8,
  AIGPU_TYPE_TRACE = 9
};

uint32_t aigpuApiVersion(void);
const char* aigpuResultName(aigpuResult status);

// The returned diagnostic belongs to the calling thread. Copy it before
// the next call returning an aigpuResult, including a successful call.
const char* aigpuLastError(void);
aigpuResult aigpuHandleType(aigpuHandle object, aigpuObjectType* type);
aigpuResult aigpuRetain(aigpuHandle object);
aigpuResult aigpuRelease(aigpuHandle object);

typedef uint32_t aigpuPriority;
enum {
  AIGPU_PRIORITY_LOW = 0,
  AIGPU_PRIORITY_NORMAL = 1,
  AIGPU_PRIORITY_HIGH = 2
};

typedef uint32_t aigpuAccess;
enum {
  AIGPU_READ = 0,
  AIGPU_WRITE = 1,
  AIGPU_READ_WRITE = 2
};

typedef struct {
  size_t struct_size;
  size_t workers;
  size_t queue_capacity;
  size_t dependency_budget;
  size_t memory_limit;
  size_t slab_size;
  size_t cache_limit;
  size_t staging_limit;
  size_t trace_capacity;
} aigpuContextOptions;

typedef struct {
  size_t live_buffers;
  size_t live_bytes;
  size_t reserved_bytes;
  size_t idle_bytes;
  size_t peak_live_bytes;
  size_t peak_reserved_bytes;
  uint64_t slab_allocations;
  uint64_t slab_evictions;
  uint64_t reused_buffers;
} aigpuPoolStats;

typedef struct {
  uint64_t submitted;
  uint64_t succeeded;
  uint64_t failed;
  uint64_t cancelled;
  uint64_t skipped;
  uint64_t dropped_traces;
  size_t running;
  size_t outstanding;
  size_t peak_outstanding;
  size_t dependencies;
  size_t peak_dependencies;
} aigpuQueueStats;

typedef struct {
  uint64_t allocation_id;
  size_t offset;
  size_t bytes;
  uint32_t active;
} aigpuBufferInfo;

typedef struct {
  uint64_t id;
  aigpuPriority priority;
} aigpuStreamInfo;

typedef struct {
  aigpuResult status;
  aigpuResult cause;
  uint64_t origin;
} aigpuCompletion;

typedef struct {
  uint64_t context;
  uint64_t job;
  uint64_t stream;
  uint64_t queued_ns;
  uint64_t start_ns;
  uint64_t finish_ns;
  size_t bytes_read;
  size_t bytes_written;
  size_t dependency_count;
  size_t hazards;
  uint32_t worker;
  aigpuPriority priority;
  aigpuCompletion completion;
  char kind[AIGPU_KIND_CAPACITY];
  char label[AIGPU_LABEL_CAPACITY];
} aigpuProfile;

// Host execution is explicit. A null options pointer selects the defaults.
// Close stops admission and drains the context. It does not release handles.
aigpuResult aigpuContextOptionsInit(aigpuContextOptions* options);
aigpuResult aigpuContextCreateHost(const aigpuContextOptions* options, aigpuContext* context);
aigpuResult aigpuContextId(aigpuContext context, uint64_t* id);
aigpuResult aigpuContextClose(aigpuContext context);
aigpuResult aigpuContextPoolStats(aigpuContext context, aigpuPoolStats* stats);
aigpuResult aigpuContextQueueStats(aigpuContext context, aigpuQueueStats* stats);
aigpuResult aigpuContextTrim(aigpuContext context, size_t keep_bytes, size_t* reclaimed);

// Query and synchronize return the command status, including asynchronous
// failures. Optional completion receives the status, root cause and job ID.
// Context synchronization waits for a snapshot of outstanding commands.
aigpuResult aigpuContextSynchronize(aigpuContext context, uint64_t timeout_ns,
                                    aigpuCompletion* completion);
aigpuResult aigpuStreamCreate(aigpuContext context, aigpuPriority priority, aigpuStream* stream);
aigpuResult aigpuStreamGetInfo(aigpuStream stream, aigpuStreamInfo* info);
aigpuResult aigpuStreamQuery(aigpuStream stream, aigpuCompletion* completion);
aigpuResult aigpuStreamSynchronize(aigpuStream stream, uint64_t timeout_ns,
                                   aigpuCompletion* completion);
aigpuResult aigpuStreamReset(aigpuStream stream);

aigpuResult aigpuBufferAllocate(aigpuContext context, size_t bytes, aigpuBuffer* buffer);
aigpuResult aigpuBufferSlice(aigpuBuffer buffer, size_t offset, size_t bytes, aigpuBuffer* slice);
aigpuResult aigpuBufferGetInfo(aigpuBuffer buffer, aigpuBufferInfo* info);
aigpuResult aigpuBufferOverlaps(aigpuBuffer first, aigpuBuffer second, uint32_t* overlaps);
aigpuResult aigpuBufferContains(aigpuBuffer outer, aigpuBuffer inner, uint32_t* contains);

// Ticket-producing calls retain submitted work. Upload and fill capture
// their inputs before returning. Downloads own their destination storage.
aigpuResult aigpuStreamSubmit(aigpuStream stream, aigpuCommand command, size_t wait_count,
                              const aigpuTicket* waits, aigpuTicket* ticket);
aigpuResult aigpuStreamWait(aigpuStream stream, aigpuTicket before, aigpuTicket* ticket);
aigpuResult aigpuStreamUpload(aigpuStream stream, aigpuBuffer destination, const void* source,
                              size_t bytes, aigpuTicket* ticket);
aigpuResult aigpuStreamCopy(aigpuStream stream, aigpuBuffer destination, aigpuBuffer source,
                            aigpuTicket* ticket);
aigpuResult aigpuStreamFill(aigpuStream stream, aigpuBuffer destination, uint8_t value,
                            aigpuTicket* ticket);
aigpuResult aigpuStreamDownload(aigpuStream stream, aigpuBuffer source, aigpuReadback* readback);
aigpuResult aigpuStreamRetire(aigpuStream stream, aigpuBuffer whole, aigpuTicket* ticket);
aigpuResult aigpuReadbackTicket(aigpuReadback readback, aigpuTicket* ticket);

// Copies the whole completed transfer. Query its size with (NULL, 0).
// bytes is required. A short destination returns AIGPU_OUT_OF_RANGE and
// sets bytes to the required capacity without modifying the destination.
aigpuResult aigpuReadbackCopy(aigpuReadback readback, void* destination, size_t capacity,
                              size_t* bytes);

// Record and snapshot return independent references to immutable tickets.
// generation may be null. Previously submitted waits never retarget.
aigpuResult aigpuEventCreate(aigpuEvent* event);
aigpuResult aigpuEventRecord(aigpuEvent event, aigpuStream stream, uint64_t* generation,
                             aigpuTicket* ticket);
aigpuResult aigpuEventSnapshot(aigpuEvent event, uint64_t* generation, aigpuTicket* ticket);
aigpuResult aigpuEventWait(aigpuEvent event, aigpuStream stream, aigpuTicket* ticket);
aigpuResult aigpuTicketId(aigpuTicket ticket, uint64_t* id);
aigpuResult aigpuTicketQuery(aigpuTicket ticket, aigpuCompletion* completion);
aigpuResult aigpuTicketWait(aigpuTicket ticket, uint64_t timeout_ns, aigpuCompletion* completion);
aigpuResult aigpuTicketCancel(aigpuTicket ticket, uint32_t* accepted);
aigpuResult aigpuTicketProfile(aigpuTicket ticket, aigpuProfile* profile);

// String outputs use the same sizing rules as aigpuReadbackCopy. Required
// bytes always include the terminating NUL.
aigpuResult aigpuTicketMessage(aigpuTicket ticket, char* destination, size_t capacity, size_t* bytes);

typedef struct {
  aigpuBuffer buffer;
  aigpuAccess mode;
} aigpuUse;

typedef struct {
  const void* input;
  void* output;
  size_t bytes;
  aigpuAccess mode;
} aigpuArgument;

// Pointers last only for the call. Unavailable access directions are null.
// A non-success return discards staged writes. Replay can invoke the same
// callback concurrently. The optional destructor takes ownership of data
// only after successful creation and runs once on final release, possibly
// on a worker thread. Callbacks and destructors must not throw.
typedef aigpuResult (*aigpuHostFunction)(void* data, const aigpuArgument* args, size_t count);
typedef void (*aigpuDestroyFunction)(void* data);

aigpuResult aigpuCallbackCreate(aigpuHostFunction function, void* data,
                                aigpuDestroyFunction destroy, aigpuCallback* callback);
aigpuResult aigpuCommandMarker(const char* label, aigpuCommand* command);
aigpuResult aigpuCommandHost(const char* label, size_t count, const aigpuUse* uses,
                             aigpuCallback callback, aigpuCommand* command);
aigpuResult aigpuCommandCopy(aigpuBuffer destination, aigpuBuffer source, aigpuCommand* command);
aigpuResult aigpuCommandUpload(aigpuBuffer destination, const void* source,
                               size_t bytes, aigpuCommand* command);
aigpuResult aigpuCommandFill(aigpuBuffer destination, const void* pattern,
                             size_t bytes, aigpuCommand* command);
aigpuResult aigpuCommandLabel(aigpuCommand command, char* destination, size_t capacity, size_t* bytes);
aigpuResult aigpuCommandKind(aigpuCommand command, char* destination, size_t capacity, size_t* bytes);

#ifdef __cplusplus
}
#endif
#endif
