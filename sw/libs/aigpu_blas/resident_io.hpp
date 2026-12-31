// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "resident.hpp"

namespace aigpu::blas::wmma::detail {

Outcome capabilities(Context context);
Outcome native(vx_result_t result, Stage stage);

class Allocation {
public:
  Allocation() = default;
  Allocation(const Allocation&) = delete;
  Allocation& operator=(const Allocation&) = delete;
  ~Allocation();

  Outcome allocate(Context context, size_t bytes);
  Buffer buffer() const {
    return buffer_;
  }

  Outcome write(Context context, size_t offset, const void* data, size_t bytes, Stage stage) const;
  Outcome read(Context context, size_t offset, void* data, size_t bytes, Stage stage) const;

private:
  vx_buffer_h handle_{};
  Buffer buffer_{};
};

class Entry {
public:
  Entry() = default;
  Entry(const Entry&) = delete;
  Entry& operator=(const Entry&) = delete;
  ~Entry();

  Outcome resolve(Context context, const char* name);

  template <typename Arguments>
  Outcome run(Context context, const Arguments& arguments, const Allocation& reports,
              Stage stage) const {
    return launch(context, &arguments, sizeof(arguments), arguments.dispatch, reports, stage);
  }

private:
  Outcome launch(Context context, const void* args, size_t bytes, Dispatch dispatch,
                 const Allocation& reports, Stage stage) const;

  vx_kernel_h kernel_{};
};

Status grid(size_t items, uint32_t max_blocks, uint32_t& blocks, size_t& bytes);

} // namespace aigpu::blas::wmma::detail
