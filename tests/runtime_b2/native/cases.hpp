// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "../check.hpp"
#include "args.hpp"

#include <aigpu/native.hpp>
#include <aigpu/graph.hpp>

namespace cases {

namespace b2 = aigpu::b2;
namespace vx = b2::native;
using b2::Code;
using b2::Mode;

void image();
void geometry(const vx::Capabilities& caps);
void pool(const vx::Device& device);
void pipeline(const vx::Device& device, const vx::Module& module);
void dispatch(const vx::Device& device, const vx::Module& module);
void bridge(const vx::Device& device, const vx::Module& module);
void wmma(const vx::Device& device, const vx::Module& module);

vx::Launch affine(const vx::Module& module, const vx::Buffer& destination,
                  const vx::Buffer& source, std::uint32_t scale, std::uint32_t bias,
                  vx::Dimensions shape, vx::Dimensions block);

} // namespace cases
