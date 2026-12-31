// SPDX-License-Identifier: Apache-2.0
#include "state.hpp"

#include <system_error>

namespace aigpu::b2::drm {
namespace {

Code classify(int status) {
  switch (status) {
  case -EINVAL:
  case -EALREADY:
    return Code::invalid_argument;
  case -EOVERFLOW:
  case -ERANGE:
  case -E2BIG:
    return Code::out_of_range;
  case -ENOENT:
  case -EBADF:
    return Code::invalid_handle;
  case -EFAULT:
    return Code::unmapped;
  case -ENOMEM:
  case -EDQUOT:
  case -ENOSPC:
    return Code::out_of_memory;
  case -EMFILE:
    return Code::queue_full;
  case -ECANCELED:
    return Code::cancelled;
  case -ETIMEDOUT:
    return Code::timeout;
  case -ENODEV:
    return Code::closed;
  case -EAGAIN:
  case -EBUSY:
  case -EINPROGRESS:
  case -ESTALE:
    return Code::busy;
  case -EACCES:
  case -EPERM:
    return Code::access_denied;
  case -ENOTTY:
  case -EOPNOTSUPP:
    return Code::not_supported;
  case -EPROTO:
  case -EUCLEAN:
    return Code::malformed_data;
  case -EIO:
    return Code::io_error;
  default:
    return Code::backend_error;
  }
}

int normalize(int status) {
  return status >= -4095 && status < 0 ? status : -EPROTO;
}

std::string describe(int status, const char* operation, Progress progress) {
  std::string result = operation ? operation : "DRM request";
  result += " failed (";
  result += std::to_string(status);
  result += ", ";
  result += std::generic_category().message(-status);
  result += ")";
  if (progress.completed) {
    result += " after " + std::to_string(progress.completed) + " bytes";
  }
  return result;
}

} // namespace

DriverError::DriverError(int status, const char* operation, Progress progress)
  : Error(classify(normalize(status)), describe(normalize(status), operation, progress))
  , status_(normalize(status))
  , progress_(progress) {
}

int DriverError::status() const noexcept {
  return status_;
}

Progress DriverError::progress() const noexcept {
  return progress_;
}

} // namespace aigpu::b2::drm
