// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_B2_TENSOR_H
#define AIGPU_B2_TENSOR_H

#include <aigpu.h>

#ifdef __cplusplus
extern "C" {
#endif

#define AIGPU_MAX_RANK 8u

typedef aigpuHandle aigpuTensor;
enum { AIGPU_TYPE_TENSOR = 40 };

typedef struct {
  size_t rank;
  size_t element_bytes;
  size_t elements;
  size_t packed_bytes;
  size_t origin;
  size_t shape[AIGPU_MAX_RANK];
  ptrdiff_t strides[AIGPU_MAX_RANK];
  uint32_t contiguous;
  uint32_t dense;
  uint32_t writable;
} aigpuTensorInfo;

typedef struct {
  size_t logical_bytes;
  size_t staging_bytes;
  size_t blocks;
  size_t bytes_per_block;
  uint32_t overlapping_storage;
  uint32_t preserves_padding;
} aigpuTensorCopyInfo;

typedef uint32_t aigpuIndexWidth;
enum {
  AIGPU_INDEX_I32 = 0,
  AIGPU_INDEX_I64 = 1
};

typedef struct {
  aigpuBuffer storage;
  aigpuIndexWidth width;
  uint32_t allow_negative;
} aigpuAxisIndex;

typedef uint32_t aigpuDuplicatePolicy;
enum {
  AIGPU_REJECT_DUPLICATES = 0,
  AIGPU_KEEP_FIRST = 1,
  AIGPU_KEEP_LAST = 2
};

typedef uint32_t aigpuPadding;
enum {
  AIGPU_PAD_CONSTANT = 0,
  AIGPU_PAD_EDGE = 1,
  AIGPU_PAD_REFLECT = 2,
  AIGPU_PAD_SYMMETRIC = 3,
  AIGPU_PAD_CIRCULAR = 4
};

// Shape, stride and coordinate arrays contain rank entries. Strides and
// offsets are in bytes. The supplied origin is relative to the supplied
// storage. Query results are relative to the smallest enclosing range.
aigpuResult aigpuTensorContiguous(aigpuBuffer storage, size_t element_bytes,
                                  size_t rank, const size_t* shape, aigpuTensor* tensor);
aigpuResult aigpuTensorStrided(aigpuBuffer storage, size_t element_bytes,
                               size_t rank, const size_t* shape, const ptrdiff_t* strides,
                               size_t origin, aigpuTensor* tensor);
aigpuResult aigpuTensorGetInfo(aigpuTensor tensor, aigpuTensorInfo* info);
aigpuResult aigpuTensorStorage(aigpuTensor tensor, aigpuBuffer* storage);
aigpuResult aigpuTensorOffset(aigpuTensor tensor, size_t rank, const size_t* coordinates,
                              size_t* byte_offset);
aigpuResult aigpuTensorLinearOffset(aigpuTensor tensor, size_t index, size_t* byte_offset);

// Views never allocate new tensor storage. Reverse, slice and permutation
// preserve strides, including negative and broadcast strides.
aigpuResult aigpuTensorSlice(aigpuTensor source, size_t axis, size_t first, size_t count,
                             ptrdiff_t step, aigpuTensor* result);
aigpuResult aigpuTensorWindow(aigpuTensor source, size_t rank, const size_t* first,
                              const size_t* shape, aigpuTensor* result);
aigpuResult aigpuTensorReverse(aigpuTensor source, size_t axis, aigpuTensor* result);
aigpuResult aigpuTensorPermute(aigpuTensor source, size_t rank, const size_t* order,
                               aigpuTensor* result);
aigpuResult aigpuTensorTranspose(aigpuTensor source, size_t a, size_t b, aigpuTensor* result);
aigpuResult aigpuTensorBroadcast(aigpuTensor source, size_t rank, const size_t* shape,
                                 aigpuTensor* result);
aigpuResult aigpuTensorReshape(aigpuTensor source, size_t rank, const size_t* shape,
                               aigpuTensor* result);
aigpuResult aigpuTensorWindows(aigpuTensor source, size_t axis, size_t width, size_t step,
                               size_t dilation, aigpuTensor* result);

// Transfers snapshot inputs. Output elements may not overlap each other.
// Padding and holes in a writable view retain their previous bytes.
aigpuResult aigpuTensorDescribeCopy(aigpuTensor destination, aigpuTensor source,
                                    aigpuTensorCopyInfo* info);
aigpuResult aigpuCommandTensorCopy(aigpuTensor destination, aigpuTensor source,
                                   aigpuCommand* command);
aigpuResult aigpuCommandTensorPack(aigpuBuffer destination, aigpuTensor source,
                                   aigpuCommand* command);
aigpuResult aigpuCommandTensorUnpack(aigpuTensor destination, aigpuBuffer source,
                                     aigpuCommand* command);
aigpuResult aigpuCommandTensorFill(aigpuTensor destination, const void* element, size_t bytes,
                                   aigpuCommand* command);
aigpuResult aigpuCommandTensorConcat(aigpuTensor destination, size_t axis,
                                     size_t count, const aigpuTensor* sources,
                                     aigpuCommand* command);
aigpuResult aigpuCommandTensorSplit(size_t count, const aigpuTensor* destinations,
                                    size_t axis, aigpuTensor source, aigpuCommand* command);

// Indices are packed little-endian signed integers, resolved at execution.
// Repeated indices are ordered by their position in the submitted vector.
aigpuResult aigpuCommandTensorGather(aigpuTensor destination, aigpuTensor source, size_t axis,
                                     const aigpuAxisIndex* indices, aigpuCommand* command);
aigpuResult aigpuCommandTensorScatter(aigpuTensor destination, aigpuTensor source, size_t axis,
                                      const aigpuAxisIndex* indices, aigpuDuplicatePolicy policy,
                                      aigpuCommand* command);

// Omit the element with (NULL, 0) for zero padding and nonconstant modes.
// The destination shape determines the number of elements padded at end.
aigpuResult aigpuCommandTensorPad(aigpuTensor destination, aigpuTensor source,
                                  size_t rank, const size_t* before, aigpuPadding mode,
                                  const void* element, size_t bytes, aigpuCommand* command);

#ifdef __cplusplus
}
#endif
#endif
