// SPDX-License-Identifier: (GPL-2.0-only OR Apache-2.0)
#include "memory.h"

/* Sv48 base-page walk. Directory PPNs identify table pages. A leaf
 * holds a context-private object slot and a page within that slot.
 * These numbers are not CPU PFNs or DMA addresses. */
#define AG_PTE_V 1ULL
#define AG_PTE_R 2ULL
#define AG_PTE_W 4ULL
#define AG_PTE_U 16ULL
#define AG_PTE_A 64ULL
#define AG_PTE_D 128ULL
#define AG_PTE_FLAGS 1023ULL
#define AG_PTE_SHIFT 10U
#define AG_SLOT_SHIFT 12U
#define AG_PAGE_MASK ((1ULL << AG_SLOT_SHIFT) - 1)

_Static_assert(sizeof(struct ag_pt_page) == DRM_AIGPU_PAGE_BYTES, "Sv48 table page");
_Static_assert(AG_OBJECT_LIMIT / DRM_AIGPU_PAGE_BYTES <= (1ULL << AG_SLOT_SHIFT),
               "object page fits leaf encoding");

static __u32 ag_vpn(__u64 address, unsigned int level) {
  return (address >> (12 + 9 * level)) & 511U;
}

static int ag_add_node(struct ag_table *table, __u32 limit, __u64 *number) {
  struct ag_pt_page *page;

  if (table->count >= limit || table->count >= AG_TABLE_LIMIT) {
    return -ENOSPC;
  }
  page = ag_zeroed(sizeof(*page));
  if (!page) {
    return -ENOMEM;
  }
  table->nodes[table->count++] = page;
  *number = table->count;
  return 0;
}

static int ag_insert_page(struct ag_table *table, __u32 limit, __u64 address,
                          __u64 frame, __u32 access) {
  struct ag_pt_page *node = table->nodes[0];
  unsigned int level;
  __u64 *leaf;

  for (level = 3; level; --level) {
    __u64 *entry = &node->entries[ag_vpn(address, level)];
    __u64 number;

    if (!*entry) {
      int rc = ag_add_node(table, limit, &number);

      if (rc) {
        return rc;
      }
      *entry = (number << AG_PTE_SHIFT) | AG_PTE_V;
    } else {
      number = *entry >> AG_PTE_SHIFT;
    }
    node = table->nodes[number - 1];
  }
  leaf = &node->entries[ag_vpn(address, 0)];
  if (*leaf) {
    return -EEXIST;
  }
  *leaf = (frame << AG_PTE_SHIFT) | AG_PTE_V | AG_PTE_R | AG_PTE_U;
  if (access & DRM_AIGPU_ACCESS_WRITE) {
    *leaf |= AG_PTE_W;
  }
  return 0;
}

void ag_table_destroy(struct ag_table *table) {
  __u32 i;

  if (!table) {
    return;
  }
  for (i = 0; i < table->count; ++i) {
    ag_delete(table->nodes[i]);
  }
  ag_delete(table);
}

int ag_table_build(const struct ag_view *view, __u32 limit, struct ag_table **out) {
  struct ag_table *table;
  __u64 root;
  __u32 i;
  int rc;

  if (!view->count) {
    *out = NULL;
    return 0;
  }
  table = ag_zeroed(sizeof(*table));
  if (!table) {
    return -ENOMEM;
  }
  rc = ag_add_node(table, limit, &root);
  if (rc) {
    goto failed;
  }
  for (i = 0; i < view->count; ++i) {
    const struct ag_mapping *entry = &view->entries[i];
    __u64 base = (__u64)(entry->object->slot + 1) << AG_SLOT_SHIFT;
    __u64 offset;

    for (offset = 0; offset < entry->bytes; offset += DRM_AIGPU_PAGE_BYTES) {
      __u64 frame = base | ((entry->offset + offset) / DRM_AIGPU_PAGE_BYTES);

      rc = ag_insert_page(table, limit, entry->address + offset, frame, entry->access);
      if (rc) {
        goto failed;
      }
    }
  }
  *out = table;
  return 0;

failed:
  ag_table_destroy(table);
  return rc;
}

static int ag_recover_leaf(const struct ag_space *space, __u64 *entry, __u64 address,
                           __u32 access, struct ag_walk *result) {
  __u64 frame = *entry >> AG_PTE_SHIFT;
  __u64 owner = frame >> AG_SLOT_SHIFT;
  __u64 flags = *entry & AG_PTE_FLAGS;
  __u64 required = AG_PTE_V | AG_PTE_U | AG_PTE_R;
  __u32 granted = (flags & AG_PTE_W) ? AG_RW : DRM_AIGPU_ACCESS_READ;
  struct ag_object *object;
  __u64 offset;

  if (!flags) {
    return -EFAULT;
  }
  if ((flags & required) != required || flags & ~(required | AG_PTE_W | AG_PTE_A | AG_PTE_D)
      || !owner || owner > DRM_AIGPU_MAX_OBJECTS) {
    return -EUCLEAN;
  }
  object = space->objects[owner - 1];
  offset = ((frame & AG_PAGE_MASK) * DRM_AIGPU_PAGE_BYTES) + (address % DRM_AIGPU_PAGE_BYTES);
  if (!object || offset >= object->bytes || (granted & ~object->access)) {
    return -EUCLEAN;
  }
  if (access & ~granted) {
    return -EACCES;
  }
  result->object = object;
  result->entry = entry;
  result->offset = offset;
  result->access = granted;
  return 0;
}

int ag_walk_page(const struct ag_space *space, __u64 address, __u32 access, struct ag_walk *result) {
  const struct ag_table *table = space->table;
  struct ag_pt_page *node;
  unsigned int level;

  if (!ag_user_range(address, 1) || !table) {
    return -EFAULT;
  }
  node = table->nodes[0];
  for (level = 3; level; --level) {
    __u64 entry = node->entries[ag_vpn(address, level)];
    __u64 number = entry >> AG_PTE_SHIFT;

    if (!entry) {
      return -EFAULT;
    }
    if ((entry & AG_PTE_FLAGS) != AG_PTE_V || !number || number > table->count) {
      return -EUCLEAN;
    }
    node = table->nodes[number - 1];
  }
  return ag_recover_leaf(space, &node->entries[ag_vpn(address, 0)], address, access, result);
}

__u32 ag_page_marks(const struct ag_walk *walk) {
  __u32 marks = 0;

  if (*walk->entry & AG_PTE_A) {
    marks |= DRM_AIGPU_MARK_ACCESSED;
  }
  if (*walk->entry & AG_PTE_D) {
    marks |= DRM_AIGPU_MARK_DIRTY;
  }
  return marks;
}

void ag_mark_page(const struct ag_walk *walk, bool write) {
  *walk->entry |= AG_PTE_A | (write ? AG_PTE_D : 0);
}
