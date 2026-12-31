// SPDX-License-Identifier: Apache-2.0
#pragma once

#include "parameters.hpp"
#include "../batch/program.hpp"
#include "../batch/sequence.hpp"

namespace aigpu::dnn::recurrent {

using batch::Invocation;
using batch::Stage;

inline Invocation invocation(const Forward& pass) {
  return {"aigpu_recurrent_forward", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Reverse& pass) {
  return {"aigpu_recurrent_reverse", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Inputs& pass) {
  return {"aigpu_recurrent_inputs", pass.tasks(), Stage::multiply};
}

inline Invocation invocation(const Parameters& pass) {
  return {"aigpu_recurrent_parameters", pass.tasks(), Stage::reduce};
}

template <typename Backend>
batch::Outcome execute(Backend& backend, const Data& data) {
  return batch::program<detail::Forward, detail::Reverse, detail::Inputs, detail::Parameters>(backend,
                                                                                             data);
}

using Bridge = batch::SequenceBridge<Model, Arrays, Sizes>;

} // namespace aigpu::dnn::recurrent
