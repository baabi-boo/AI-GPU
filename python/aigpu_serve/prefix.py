# SPDX-License-Identifier: Apache-2.0
"""Page-granular radix index with namespace isolation and leaf eviction."""

from __future__ import annotations

from dataclasses import dataclass, field
import heapq

from .errors import check, identifier, integer, state
from .pool import Page, PagePool


@dataclass(slots=True, eq=False)
class Branch:
    namespace: str
    token_ids: tuple[int, ...]
    parent: Branch | None
    page: Page | None
    serial: int
    last_use: int
    children: dict = field(default_factory=dict)

    @property
    def leaf(self):
        return not self.children and self.parent is not None


@dataclass(frozen=True, slots=True)
class PrefixStats:
    namespaces: int
    pages: int
    capacity: int
    searches: int
    hits: int
    tokens_examined: int
    tokens_reused: int
    insertions: int
    evictions: int
    reclaimed: int

    @property
    def reuse(self):
        return self.tokens_reused / self.tokens_examined if self.tokens_examined else 0.0


class PrefixIndex:
    """One reference per indexed block regardless of active reader count.

    Full pages are immutable while retained. The cache can drop its last
    reference to a live entry without invalidating an active sequence.
    The caller owns a single-threaded scheduler and validates token IDs.
    """

    def __init__(self, pool, capacity):
        check(isinstance(pool, PagePool), "expected a page pool")
        self.pool = pool
        self.stride = pool.geometry.page_size
        self.capacity = integer(capacity, "prefix capacity", 0, pool.total)
        self._roots = {}
        self._nodes = {}
        self._leaves = []
        self._tick = self._next = 0
        self._queries = self._hits = self._requested = self._matched = 0
        self._inserts = self._evicted = self._reclaimed = 0

    def __len__(self):
        return len(self._nodes)

    def stats(self):
        return PrefixStats(len(self._roots), len(self), self.capacity, self._queries,
                           self._hits, self._requested, self._matched, self._inserts,
                           self._evicted, self._reclaimed)

    def _touch(self, node):
        self._tick += 1
        node.last_use = self._tick
        if node.leaf:
            heapq.heappush(self._leaves, (self._tick, node.serial))
            self._compact()

    def _compact(self):
        # Entries for former leaves and superseded touches are lazy-deleted.
        if len(self._leaves) > max(32, 3 * len(self)):
            self._leaves = [(n.last_use, n.serial) for n in self._nodes.values() if n.leaf]
            heapq.heapify(self._leaves)

    def lookup(self, namespace, token_ids, *, limit=None, record=True):
        """Return borrowed pages. Retain before any mutation or eviction."""
        namespace = identifier(namespace, "prefix namespace")
        n = len(token_ids)
        if limit is not None:
            n = min(n, integer(limit, "lookup limit"))
        node = self._roots.get(namespace)
        found = []
        if node is not None:
            for start in range(0, n - self.stride + 1, self.stride):
                block = tuple(token_ids[start:start + self.stride])
                node = node.children.get(block)
                if node is None:
                    break
                if record:
                    self._touch(node)
                found.append(node.page)
        if record:
            self._queries += 1
            self._hits += int(bool(found))
            self._requested += n
            self._matched += len(found) * self.stride
        return tuple(found)

    def publish(self, namespace, token_ids, pages):
        """Index resident full blocks. Equivalent existing paths win."""
        namespace = identifier(namespace, "prefix namespace")
        count = min(len(token_ids) // self.stride, self.capacity)
        if not count:
            return 0
        check(len(pages) >= count, "too few pages for prefix")
        for page in pages[:count]:
            self.pool.validate(page)
        node = self._roots.get(namespace)
        if node is None:
            node = Branch(namespace, (), None, None, 0, 0)
            self._roots[namespace] = node
        inserted = 0
        for index in range(count):
            start = index * self.stride
            block = tuple(token_ids[start:start + self.stride])
            child = node.children.get(block)
            if child is None:
                self._next += 1
                page = pages[index]
                self.pool.retain((page,))
                child = Branch(namespace, block, node, page, self._next, 0)
                self._nodes[child.serial] = child
                node.children[block] = child
                self._inserts += 1
                inserted += 1
            self._touch(child)
            node = child
        self.trim(self.capacity)
        return inserted

    def _oldest_leaf(self):
        while self._leaves:
            timestamp, serial = heapq.heappop(self._leaves)
            node = self._nodes.get(serial)
            if node and node.leaf and node.last_use == timestamp:
                return node
        state(False, "prefix index has no evictable leaf")

    def _remove(self, node):
        state(node.leaf, "cannot remove an interior prefix")
        parent = node.parent
        del parent.children[node.token_ids]
        del self._nodes[node.serial]
        if parent.leaf:
            heapq.heappush(self._leaves, (parent.last_use, parent.serial))
        elif not parent.children:
            del self._roots[node.namespace]
        reclaim = self.pool.references(node.page) == 1
        self.pool.release((node.page,))
        self._evicted += 1
        self._reclaimed += int(reclaim)
        self._compact()
        return reclaim

    def trim(self, pages=0):
        limit = integer(pages, "prefix limit")
        reclaimed = 0
        while len(self) > limit:
            reclaimed += self._remove(self._oldest_leaf())
        return reclaimed

    def make_room(self, pages):
        """Reclaim storage until a reservation fits or only active owners remain."""
        required = integer(pages, "requested pages")
        while self.pool.available < required and self._nodes:
            self._remove(self._oldest_leaf())
        return self.pool.available >= required

    def invalidate(self, namespace):
        name = identifier(namespace, "prefix namespace")
        root = self._roots.get(name)
        if root is None:
            return 0
        stack = [root]
        removed = 0
        while stack:
            node = stack[-1]
            if node.children:
                stack.append(next(iter(node.children.values())))
                continue
            stack.pop()
            if node is not root:
                self._remove(node)
                removed += 1
        return removed

    def owners(self):
        return tuple(node.page for node in self._nodes.values())

    def audit(self):
        reachable = set()
        stack = list(self._roots.values())
        active = set(self._leaves)
        state(len(self) <= self.capacity, "prefix capacity exceeded")
        while stack:
            node = stack.pop()
            if node.parent is None:
                state(node.page is None and node.children, "empty prefix root")
                state(self._roots[node.namespace] is node, "prefix root detached")
            else:
                state(node.serial not in reachable, "prefix cycle or duplicate child")
                reachable.add(node.serial)
                state(self._nodes[node.serial] is node, "unregistered prefix node")
                state(len(node.token_ids) == self.stride, "partial prefix page")
                self.pool.validate(node.page)
                if node.leaf:
                    state((node.last_use, node.serial) in active, "missing eviction record")
            for block, child in node.children.items():
                state(child.parent is node and child.namespace == node.namespace,
                      "wrong prefix parent")
                state(child.token_ids == block, "wrong prefix key")
                stack.append(child)
        state(reachable == set(self._nodes), "unreachable prefix pages")
