// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_B2_PARTITION_H
#define AIGPU_B2_PARTITION_H

#include <aigpu.h>

#ifdef __cplusplus
extern "C" {
#endif

// Logical resource admission and peer transfers for host contexts.
#define AIGPU_ANY_DEVICE UINT32_MAX
#define AIGPU_MAX_FABRIC_DEVICES 64u
#define AIGPU_MAX_FABRIC_TENANTS 4096u
#define AIGPU_MAX_SLICE_GROUP 64u
#define AIGPU_MAX_SEARCH_NODES 1048576u

typedef aigpuHandle aigpuFabric;
typedef aigpuHandle aigpuInventory;
typedef aigpuHandle aigpuProposal;
typedef aigpuHandle aigpuSliceGroup;
typedef aigpuHandle aigpuSlice;
typedef aigpuHandle aigpuPeer;
typedef aigpuHandle aigpuIncident;
enum {
  AIGPU_TYPE_FABRIC = 80,
  AIGPU_TYPE_INVENTORY = 81,
  AIGPU_TYPE_PROPOSAL = 82,
  AIGPU_TYPE_SLICE_GROUP = 83,
  AIGPU_TYPE_SLICE = 84,
  AIGPU_TYPE_PEER = 85,
  AIGPU_TYPE_INCIDENT = 86
};

typedef struct {
  uint64_t clusters;
  uint64_t cache_ways;
  uint64_t channels;
  uint64_t queues;
} aigpuMasks;

typedef struct {
  uint32_t clusters;
  uint32_t cache_ways;
  uint32_t channels;
  uint32_t queues;
} aigpuUnits;

typedef struct {
  uint32_t board;
  uint32_t die;
  aigpuMasks capacity;
  size_t bytes_per_channel;
  size_t bandwidth_units;
} aigpuFabricDevice;

typedef struct {
  size_t contexts;
  size_t workers;
  size_t memory_bytes;
  size_t staging_bytes;
  size_t queue_slots;
  size_t dependencies;
  size_t trace_slots;
  size_t bandwidth_units;
} aigpuBudget;

typedef struct {
  uint64_t id;
  aigpuBudget limit;
} aigpuTenant;

typedef struct {
  uint32_t source;
  uint32_t destination;
  size_t packets;
  size_t staging_bytes;
} aigpuRoute;

// Device ordinals are array indices. Board and die pairs must be unique.
// Routes are directed. The input arrays are borrowed only during creation.
typedef struct {
  size_t struct_size;
  size_t device_count;
  const aigpuFabricDevice* devices;
  size_t tenant_count;
  const aigpuTenant* tenants;
  size_t route_count;
  const aigpuRoute* routes;
} aigpuFabricOptions;

typedef uint32_t aigpuAffinity;
enum {
  AIGPU_AFFINITY_ANY = 0,
  AIGPU_AFFINITY_SAME_DEVICE = 1,
  AIGPU_AFFINITY_SAME_BOARD = 2,
  AIGPU_AFFINITY_DISTINCT_DEVICES = 3,
  AIGPU_AFFINITY_DISTINCT_BOARDS = 4
};

typedef uint32_t aigpuSlicePlacement;
enum {
  AIGPU_SLICE_COMPACT = 0,
  AIGPU_SLICE_SPREAD = 1
};

// A zero expected_revision accepts any current inventory. Pass a proposal's
// revision to provision against the same placement state or return AIGPU_BUSY.
typedef struct {
  size_t struct_size;
  aigpuAffinity affinity;
  aigpuSlicePlacement placement;
  uint32_t mutual_peers;
  size_t search_nodes;
  uint64_t expected_revision;
} aigpuSlicePolicy;

// Zero bits in an empty dimension allow automatic placement. Each nonzero
// dimension pins all its units and requires an explicit device ordinal.
typedef struct {
  uint32_t device;
  aigpuUnits units;
  aigpuMasks exact;
  size_t bandwidth_units;
  aigpuContextOptions execution;
} aigpuSliceRequest;

typedef struct {
  uint32_t device;
  aigpuMasks masks;
  size_t bandwidth_units;
  aigpuContextOptions execution;
  aigpuBudget charge;
} aigpuAssignment;

typedef struct {
  uint64_t revision;
  uint64_t tenant;
  size_t searched;
  size_t count;
} aigpuProposalInfo;

typedef uint32_t aigpuSlicePhase;
enum {
  AIGPU_SLICE_ACTIVE = 0,
  AIGPU_SLICE_DRAINING = 1,
  AIGPU_SLICE_RETAINED = 2,
  AIGPU_SLICE_RELEASED = 3
};

typedef uint32_t aigpuSliceStop;
enum {
  AIGPU_STOP_NONE = 0,
  AIGPU_STOP_DRAIN = 1,
  AIGPU_STOP_CANCEL = 2,
  AIGPU_STOP_QUARANTINE = 3
};

typedef struct {
  uint64_t context_id;
  uint64_t tenant;
  aigpuAssignment assignment;
  aigpuSlicePhase phase;
  aigpuSliceStop reason;
  uint64_t incident;
  aigpuPoolStats pool;
} aigpuSliceInfo;

typedef struct {
  uint64_t revision;
  size_t devices;
  size_t tenants;
  size_t routes;
  size_t slices;
  size_t incidents;
} aigpuInventoryInfo;

typedef struct {
  aigpuFabricDevice device;
  aigpuMasks available;
  aigpuMasks quarantined;
  size_t available_bandwidth;
} aigpuDeviceStatus;

typedef struct {
  aigpuTenant tenant;
  aigpuBudget used;
} aigpuTenantStatus;

typedef struct {
  aigpuRoute route;
  size_t in_flight;
  size_t staged_bytes;
  size_t peak_in_flight;
  size_t peak_staged_bytes;
  uint64_t submitted;
  uint64_t delivered;
  uint64_t discarded;
  uint64_t delivered_bytes;
  uint32_t counter_saturated;
} aigpuRouteStatus;

typedef struct {
  uint64_t id;
  uint32_t device;
  aigpuMasks masks;
  uint32_t reason;
  size_t affected;
} aigpuIncidentInfo;

// Each ticket must belong to its own endpoint's context.
typedef struct {
  size_t source_count;
  const aigpuTicket* source;
  size_t destination_count;
  const aigpuTicket* destination;
} aigpuPeerWaits;

// Both returned handles are owned. Failed admission leaves both untouched.
typedef struct {
  aigpuTicket producer;
  aigpuTicket consumer;
} aigpuExchange;

aigpuResult aigpuBudgetUnlimited(aigpuBudget* budget);
aigpuResult aigpuSliceRequestInit(aigpuSliceRequest* request);
aigpuResult aigpuSlicePolicyInit(aigpuSlicePolicy* policy);
aigpuResult aigpuFabricCreateHost(const aigpuFabricOptions* options, aigpuFabric* fabric);

// Snapshots retain values independently of the live contexts or fabric.
aigpuResult aigpuFabricInventory(aigpuFabric fabric, aigpuInventory* inventory);
aigpuResult aigpuInventoryGetInfo(aigpuInventory inventory, aigpuInventoryInfo* info);
aigpuResult aigpuInventoryDevice(aigpuInventory inventory, size_t index, aigpuDeviceStatus* status);
aigpuResult aigpuInventoryTenant(aigpuInventory inventory, size_t index, aigpuTenantStatus* status);
aigpuResult aigpuInventoryRoute(aigpuInventory inventory, size_t index, aigpuRouteStatus* status);
aigpuResult aigpuInventorySlice(aigpuInventory inventory, size_t index, aigpuSliceInfo* info);
aigpuResult aigpuInventoryIncident(aigpuInventory inventory, size_t index, aigpuIncident* incident);

// Null policy selects compact placement without affinity or a revision guard.
aigpuResult aigpuFabricPreview(aigpuFabric fabric, uint64_t tenant, size_t count,
                               const aigpuSliceRequest* requests, const aigpuSlicePolicy* policy,
                               aigpuProposal* proposal);
aigpuResult aigpuProposalGetInfo(aigpuProposal proposal, aigpuProposalInfo* info);
aigpuResult aigpuProposalAssignment(aigpuProposal proposal, size_t index, aigpuAssignment* assignment);
aigpuResult aigpuFabricProvision(aigpuFabric fabric, uint64_t tenant, size_t count,
                                 const aigpuSliceRequest* requests, const aigpuSlicePolicy* policy,
                                 aigpuSliceGroup* group);

// The group owns a reference to every slice. Slice and context accessors
// return new owning handles to the same underlying objects.
aigpuResult aigpuSliceGroupCount(aigpuSliceGroup group, size_t* count);
aigpuResult aigpuSliceGroupGet(aigpuSliceGroup group, size_t index, aigpuSlice* slice);
aigpuResult aigpuSliceGetInfo(aigpuSlice slice, aigpuSliceInfo* info);
aigpuResult aigpuSliceContext(aigpuSlice slice, aigpuContext* context);
aigpuResult aigpuSliceClose(aigpuSlice slice, uint32_t cancel_pending);

// Quarantine drains intersecting partitions and prevents reuse of the masks
// until recovery. Pass the incident ID from the same fabric to recover.
aigpuResult aigpuFabricQuarantine(aigpuFabric fabric, uint32_t device, const aigpuMasks* masks,
                                  uint32_t reason, aigpuIncident* incident);
aigpuResult aigpuIncidentGetInfo(aigpuIncident incident, aigpuIncidentInfo* info);
aigpuResult aigpuIncidentContext(aigpuIncident incident, size_t index, uint64_t* context_id);
aigpuResult aigpuFabricRecover(aigpuFabric fabric, uint64_t incident_id);

// Peer submission admits both jobs together. Null waits adds no explicit
// dependencies. A consumer waits on the producer and its local dependencies.
aigpuResult aigpuFabricConnect(aigpuFabric fabric, aigpuSlice source, aigpuSlice destination,
                               aigpuPeer* peer);
aigpuResult aigpuPeerCopy(aigpuPeer peer, aigpuStream from, aigpuBuffer source, aigpuStream to,
                          aigpuBuffer destination, const aigpuPeerWaits* waits, aigpuExchange* result);
aigpuResult aigpuPeerFence(aigpuPeer peer, aigpuStream from, aigpuStream to,
                           const aigpuPeerWaits* waits, aigpuExchange* result);
aigpuResult aigpuPeerRevoke(aigpuPeer peer);
aigpuResult aigpuPeerRevoked(aigpuPeer peer, uint32_t* revoked);
aigpuResult aigpuPeerRoute(aigpuPeer peer, aigpuRouteStatus* status);

#ifdef __cplusplus
}
#endif

#endif
