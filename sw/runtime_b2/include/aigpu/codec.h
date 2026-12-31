// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_B2_CODEC_H
#define AIGPU_B2_CODEC_H

#include <aigpu.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef aigpuHandle aigpuDecoder;
enum { AIGPU_TYPE_DECODER = 70 };

typedef uint32_t aigpuDecodeFormat;
enum {
  AIGPU_CODEC_LZ4 = 0,
  AIGPU_CODEC_SNAPPY = 1,
  AIGPU_CODEC_DEFLATE = 2,
  AIGPU_CODEC_GZIP = 3,
  AIGPU_CODEC_ZLIB = 4,
  AIGPU_CODEC_SNAPPY_STREAM = 5,
  AIGPU_CODEC_LZ4_FRAME = 6
};

typedef struct {
  size_t struct_size;
  size_t input_limit;
  size_t output_limit;
  size_t block_limit;
  uint64_t cycle_limit;
} aigpuDecoderOptions;

typedef struct {
  uint64_t attempts;
  uint64_t succeeded;
  uint64_t failed;
  uint64_t input_bytes;
  uint64_t output_bytes;
  uint64_t raw_blocks;
  uint64_t stored_blocks;
  uint64_t port_cycles;
  uint64_t port_input_bytes;
  uint64_t port_output_bytes;
  uint64_t checksum_errors;
  uint64_t protocol_errors;
  uint64_t watchdogs;
} aigpuDecoderStats;

typedef struct {
  aigpuDecodeFormat format;
  uint32_t verify_crc32;
  uint32_t crc32;
} aigpuDecodeRequest;

typedef struct {
  aigpuBuffer destination;
  aigpuBuffer source;
  aigpuDecodeRequest request;
} aigpuDecodeJob;

typedef struct {
  uint32_t reset;
  uint32_t request;
  aigpuDecodeFormat codec;
  uint32_t input_bytes;
  uint32_t output_bytes;
  uint32_t input_valid;
  uint8_t input;
  uint32_t output_ready;
  uint32_t response_ready;
} aigpuDecodeDrive;

typedef struct {
  uint32_t request_ready;
  uint32_t input_ready;
  uint32_t output_valid;
  uint8_t output;
  uint32_t last;
  uint32_t response_valid;
  uint8_t error;
} aigpuDecodeSample;

// Drive, sample before the rising edge and advance one cycle. Return
// AIGPU_SUCCESS for an observed cycle including an error response.
// Transport errors abort the transaction and are reported as backend errors.
typedef aigpuResult (*aigpuDecodeCycle)(void* data, const aigpuDecodeDrive* drive,
                                        aigpuDecodeSample* sample);

aigpuResult aigpuDecoderOptionsInit(aigpuDecoderOptions* options);
aigpuResult aigpuDecoderCreateSoftware(const aigpuDecoderOptions* options, aigpuDecoder* decoder);

// One decoder serializes all accesses to its port. Destroy, if non-null,
// takes effect only after successful creation. All dependent commands keep
// the port alive. Do not wait on this port from its own callback.
aigpuResult aigpuDecoderCreatePort(const aigpuDecoderOptions* options, aigpuDecodeCycle cycle,
                                   void* data, aigpuDestroyFunction destroy, aigpuDecoder* decoder);
aigpuResult aigpuDecoderGetStats(aigpuDecoder decoder, aigpuDecoderStats* stats);

// The output byte count is exact. The output and input may overlap. Output
// remains unchanged on failure. Null pointers require the respective size 0.
aigpuResult aigpuDecoderDecode(aigpuDecoder decoder, const aigpuDecodeRequest* request,
                               const void* input, size_t input_bytes, void* output, size_t output_bytes);

// Snapshot input bytes at execution and publish the full batch on success.
// The decoder and all buffers remain owned by the new command.
aigpuResult aigpuDecoderCommand(aigpuDecoder decoder, size_t count,
                                const aigpuDecodeJob* jobs, aigpuCommand* command);

#ifdef __cplusplus
}
#endif
#endif
