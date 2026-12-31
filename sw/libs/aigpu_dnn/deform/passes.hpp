// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "gradients.hpp"

namespace aigpu::dnn::deform {

using Prepare = batch::Pass<Model, detail::Prepare>;
using Sample = batch::Pass<Model, detail::Lower<false>>;
using Forward = batch::Pass<Model, detail::Forward>;
using Filters = batch::Pass<Model, detail::Filters>;
using Transpose = batch::Pass<Model, detail::Lower<true>>;
using Images = batch::Pass<Model, detail::Images>;
using Parameters = batch::Pass<Model, detail::Parameters>;
using Projection = batch::Pass<Model, detail::Projection>;

} // namespace aigpu::dnn::deform
