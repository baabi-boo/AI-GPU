// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

namespace aigpu::b2::drm {
namespace impl {

Object::~Object() {
  if (handle) {
    Lock lock(lease->mutex);
    int status = ag_buffer_delete(lease->api(), lease->id(), handle);
    lease->file->reclaimed(&Cleanup::objects, status);
  }
}

drm_aigpu_bo Object::info() const {
  drm_aigpu_bo result{};
  check(ag_buffer_info(lease->api(), lease->id(), handle, &result), "query DRM object");
  if (result.bytes != storage || result.domain != domain_id(domain)) {
    throw DriverError(-EPROTO, "verify DRM object");
  }
  return result;
}

Mapping::~Mapping() {
  if (base) {
    auto& lease = *object->lease;
    Lock lock(lease.mutex);
    int status = update(DRM_AIGPU_BIND_UNMAP, 0);
    --lease.mapping_count;
    lease.file->reclaimed(&Cleanup::mappings, status);
  }
}

// The lease lock covers all VM edits. Use the latest table revision,
// since installing another unrelated mapping may have advanced it.
int Mapping::update(std::uint32_t action, std::uint32_t access_bits) {
  const auto& lease = *object->lease;
  drm_aigpu_memory memory{};
  int status = ag_memory_info(lease.api(), lease.id(), &memory);
  if (status) {
    return status;
  }
  drm_aigpu_binding operation{base, object->storage, 0, 0, action, access_bits};
  return ag_vm_apply(lease.api(), lease.id(), &memory.revision, &operation, 1);
}

std::uint32_t rights(Mode mode) {
  switch (mode) {
  case Mode::read:
    return DRM_AIGPU_ACCESS_READ;
  case Mode::write:
    throw Error(Code::invalid_argument, "write-only Sv48 mapping");
  case Mode::read_write:
    return DRM_AIGPU_ACCESS_READ | DRM_AIGPU_ACCESS_WRITE;
  default:
    throw Error(Code::invalid_argument, "unknown DRM mapping rights");
  }
}

void check_whole(const Region& region) {
  require(region.size() == Access::object(region)->logical, Code::invalid_argument,
          "DRM operation requires a complete allocation");
}

} // namespace impl

using impl::Access;
using impl::Lock;
using impl::check;
using impl::require;

Region::Region(std::shared_ptr<impl::Object> object, std::shared_ptr<impl::Mapping> mapping,
               std::size_t offset, std::size_t size)
  : object_(std::move(object)), mapping_(std::move(mapping)), offset_(offset), size_(size) {
}

std::size_t Region::size() const noexcept {
  return object_ ? size_ : 0;
}

std::size_t Region::offset() const noexcept {
  return object_ ? offset_ : 0;
}

bool Region::mapped() const noexcept {
  return mapping_ != nullptr;
}

bool Region::overlaps(const Region& other) const noexcept {
  return object_ && object_ == other.object_ && offset_ < other.offset_ + other.size_
      && other.offset_ < offset_ + size_;
}

bool Region::contains(const Region& other) const noexcept {
  return object_ && object_ == other.object_ && offset_ <= other.offset_
      && offset_ + size_ >= other.offset_ + other.size_;
}

Region Region::slice(std::size_t offset, std::size_t bytes) const {
  Access::object(*this);
  detail::check_range(size_, offset, bytes);
  return Region(object_, mapping_, offset_ + offset, bytes);
}

drm_aigpu_bo Region::info() const {
  const auto& object = *Access::object(*this);
  Lock lock(object.lease->mutex);
  return object.info();
}

Region Region::map(Mode access, const Placement& options) const {
  impl::check_whole(*this);
  auto bits = impl::rights(access);
  auto& lease = *object_->lease;
  ag_gap gap{options.begin, options.end, object_->storage, options.alignment,
             options.before, options.after, options.high};
  auto mapping = std::make_shared<impl::Mapping>();
  mapping->object = object_;
  mapping->access = access;
  {
    Lock lock(lease.mutex);
    require(lease.mapping_count < DRM_AIGPU_MAX_MAPPINGS, Code::out_of_memory,
            "DRM mapping limit reached");
    __u64 base;
    __u64 revision;
    check(ag_vm_insert(lease.api(), lease.id(), object_->handle, 0, bits, &gap, &base, &revision),
          "map DRM object");
    mapping->base = base;
    ++lease.mapping_count;
  }
  return Region(object_, std::move(mapping), 0, size_);
}

std::uint64_t Region::address() const {
  return Access::mapping(*this)->base + offset_;
}

Mode Region::mode() const {
  const auto& object = *Access::object(*this);
  Lock lock(object.lease->mutex);
  if (mapping_) {
    return mapping_->access;
  }
  auto info = object.info();
  return (info.access & DRM_AIGPU_ACCESS_WRITE) ? Mode::read_write : Mode::read;
}

void Region::protect(Mode access) const {
  auto& mapping = *Access::mapping(*this);
  impl::check_whole(*this);
  auto bits = impl::rights(access);
  Lock lock(mapping.object->lease->mutex);
  check(mapping.update(DRM_AIGPU_BIND_PROTECT, bits), "protect DRM mapping");
  mapping.access = access;
}

void Region::seal() const {
  impl::check_whole(*this);
  const auto& lease = *object_->lease;
  Lock lock(object_->lease->mutex);
  check(ag_buffer_seal(lease.api(), lease.id(), object_->handle), "seal DRM object");
}

} // namespace aigpu::b2::drm
