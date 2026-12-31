// SPDX-License-Identifier: Apache-2.0
#include "native.h"
#include "native_session.hpp"

#ifdef AIGPU_FLASH_ENABLE_MLA
#include "latent/bridge.hpp"
#endif

#ifdef AIGPU_FLASH_ENABLE_MOE
#include "../aigpu_moe/training/bridge.hpp"
#endif

#ifdef AIGPU_FLASH_ENABLE_OPERATORS
#include "../aigpu_blas/operators/bridge.hpp"
#endif

#ifdef AIGPU_FLASH_ENABLE_CE
#include "../aigpu_dnn/objectives/launch.hpp"
#endif

#ifdef AIGPU_FLASH_ENABLE_ATTENTION
#include "attention/launch.hpp"
#endif

#ifdef AIGPU_FLASH_ENABLE_OPTIM
#include "../aigpu_dnn/optim/launch.hpp"
#endif

#ifdef AIGPU_FLASH_ENABLE_DELAYED
#include "../aigpu_quant/delayed/launch.hpp"
#endif

#ifdef AIGPU_FLASH_ENABLE_PACKED
#include "../aigpu_blas/packed/launch.hpp"
#endif

#ifdef AIGPU_FLASH_ENABLE_EMBEDDING
#include "../aigpu_dnn/embedding/launch.hpp"
#endif

#ifdef AIGPU_FLASH_ENABLE_QKV
#include "../aigpu_dnn/qkv/launch.hpp"
#endif

#ifdef AIGPU_FLASH_ENABLE_LM
#include "../aigpu_dnn/lm/launch.hpp"
#endif

#ifdef AIGPU_FLASH_ENABLE_FFN
#include "../aigpu_dnn/ffn/launch.hpp"
#endif

#ifdef AIGPU_FLASH_ENABLE_SSM
#include "../aigpu_dnn/ssm/launch.hpp"
#endif

#ifdef AIGPU_FLASH_ENABLE_CALLS
#include "calls/adapter.hpp"
#endif

#include <cstdio>
#include <exception>
#include <memory>
#include <mutex>
#include <new>
#include <stdexcept>

namespace aigpu::flash::native {
namespace {

thread_local char diagnostic[512]{};
std::mutex gate;
std::unique_ptr<Session> session;

int32_t fail(int32_t code, const char* message) {
  std::snprintf(diagnostic, sizeof(diagnostic), "%s", message);
  return code;
}

int32_t category(Status status) {
  switch (status) {
  case Status::ok:
    return AIGPU_FLASH_OK;
  case Status::unsupported:
    return AIGPU_FLASH_UNSUPPORTED;
  case Status::insufficient_storage:
    return AIGPU_FLASH_NO_SPACE;
  case Status::overflow:
  case Status::nonfinite:
    return AIGPU_FLASH_NUMERIC;
  case Status::rejected:
    return AIGPU_FLASH_RUNTIME;
  case Status::incomplete:
    return AIGPU_FLASH_INTERNAL;
  default:
    return AIGPU_FLASH_INVALID;
  }
}

int32_t finish(const char* operation, Outcome outcome) {
  if (outcome.success()) {
    return AIGPU_FLASH_OK;
  }
  std::snprintf(diagnostic, sizeof(diagnostic),
                "%s failed at stage %u, %s, Vortex %d (%s), slot %u, worker %u",
                operation, static_cast<unsigned>(outcome.stage), kernels::describe(outcome.status),
                static_cast<int>(outcome.runtime), vx_result_string(outcome.runtime),
                outcome.group, outcome.worker);
  return outcome.runtime != VX_SUCCESS ? static_cast<int32_t>(AIGPU_FLASH_RUNTIME)
                                       : category(outcome.status);
}

template <typename F>
int32_t protect(F action) noexcept {
  diagnostic[0] = 0;
  try {
    return action();
  } catch (const std::bad_alloc&) {
    return fail(AIGPU_FLASH_NO_SPACE, "host allocation failed");
  } catch (const std::length_error&) {
    return fail(AIGPU_FLASH_NO_SPACE, "host allocation is too large");
  } catch (const std::exception& error) {
    return fail(AIGPU_FLASH_INTERNAL, error.what());
  } catch (...) {
    return fail(AIGPU_FLASH_INTERNAL, "unexpected C++ exception");
  }
}

template <typename F>
int32_t with_session(void* handle, F action) {
  std::lock_guard<std::mutex> lock(gate);
  if (!session || session.get() != handle) {
    return fail(AIGPU_FLASH_INVALID, "expected the live native flash handle");
  }
  return action(*session);
}

template <typename Config, typename Sizes, typename Requirements>
int32_t operator_sizes(const char* name, const Config* config, Sizes* sizes, Requirements calculate) {
  return protect([&]() -> int32_t {
    if (!config || !sizes) {
      return fail(AIGPU_FLASH_INVALID, "expected operator shape and size destination");
    }
    return finish(name, calculate(*config, *sizes));
  });
}

template <typename Config, typename Arrays, typename Host>
int32_t operator_host(const char* name, const Config* config, const Arrays* arrays,
                      uint32_t workers, Host execute) {
  return protect([&]() -> int32_t {
    if (!config || !arrays) {
      return fail(AIGPU_FLASH_INVALID, "missing operator shape or arrays");
    }
    return finish(name, execute(*config, *arrays, workers));
  });
}

template <typename Config, typename Arrays, typename Device>
int32_t operator_run(const char* name, void* handle, const Config* config,
                     const Arrays* arrays, Device execute) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      if (!config || !arrays) {
        return fail(AIGPU_FLASH_INVALID, "missing operator shape or arrays");
      }
      return finish(name, execute(current.engine(), current.capacity(), *config, *arrays));
    });
  });
}

int32_t prepare(const aigpu_flash_shape* shape, Request& request) {
  if (!shape) {
    return fail(AIGPU_FLASH_INVALID, "missing attention geometry");
  }
  Status status = Request::plan(*shape, request);
  return finish("shape", {status, Stage::validate});
}

} // namespace
} // namespace aigpu::flash::native

#ifdef AIGPU_FLASH_ENABLE_CALLS
namespace aigpu::flash::native::calls::detail {

int32_t invoke(const char* name, Target target, void* handle, void* request,
               Operation operation) noexcept {
  return protect([&]() -> int32_t {
    if (!name || !request || !operation) {
      return fail(AIGPU_FLASH_INVALID, "missing operator configuration or buffers");
    }
    switch (target) {
    case Target::host:
      return finish(name, operation(request, nullptr, 0, nullptr));
    case Target::device:
      return with_session(handle, [&](Session& current) {
        return finish(name, operation(request, &current.engine(), current.capacity(),
                                      &current.resources()));
      });
    }
    return fail(AIGPU_FLASH_INVALID, "invalid operator backend");
  });
}

} // namespace aigpu::flash::native::calls::detail
#endif

using namespace aigpu::flash::native;

extern "C" const char* aigpu_flash_error(void) {
  return diagnostic;
}

extern "C" int32_t aigpu_flash_requirements(const aigpu_flash_shape* shape,
                                            aigpu_flash_sizes* sizes) {
  return protect([&]() -> int32_t {
    if (!sizes) {
      return fail(AIGPU_FLASH_INVALID, "missing sizes destination");
    }
    Request request;
    int32_t code = prepare(shape, request);
    if (code == AIGPU_FLASH_OK) {
      *sizes = request.sizes;
    }
    return code;
  });
}

extern "C" int32_t aigpu_flash_open(const char* module_path, uint32_t max_blocks, void** handle) {
  return protect([&]() -> int32_t {
    if (!handle || !module_path || !*module_path || !max_blocks) {
      return fail(AIGPU_FLASH_INVALID, "expected a module path, a block limit and a handle destination");
    }
    std::lock_guard<std::mutex> lock(gate);
    if (session) {
      return fail(AIGPU_FLASH_BUSY, "a native flash session is already live");
    }
    auto owner = std::make_unique<Session>();
    auto outcome = owner->open(module_path, max_blocks);
    if (!outcome.success()) {
      return finish("open", outcome);
    }
    session = std::move(owner);
    *handle = session.get();
    return AIGPU_FLASH_OK;
  });
}

extern "C" int32_t aigpu_flash_close(void* handle) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      auto outcome = current.close();
      session.reset();
      return finish("close", outcome);
    });
  });
}

extern "C" int32_t aigpu_flash_run(void* handle, const aigpu_flash_shape* shape,
                                   const float* q, const float* k, const float* v,
                                   const uint32_t* pages, float* y) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      Request request;
      int32_t code = prepare(shape, request);
      if (code != AIGPU_FLASH_OK) {
        return code;
      }
      Execution launch;
      return finish("attention", launch.run(current, request, {q, k, v, pages, y}));
    });
  });
}

#ifdef AIGPU_FLASH_ENABLE_MLA

using aigpu::flash::Stage;
using aigpu::flash::Status;

extern "C" int32_t aigpu_mla_requirements(const aigpu_mla_shape* shape, aigpu_mla_sizes* sizes) {
  return protect([&]() -> int32_t {
    if (!shape || !sizes) {
      return fail(AIGPU_FLASH_INVALID, "expected latent geometry and size destination");
    }
    LatentRequest request;
    Status status = LatentRequest::plan(*shape, request);
    if (status == Status::ok) {
      *sizes = request.sizes;
    }
    return finish("latent shape", {status, Stage::validate});
  });
}

extern "C" int32_t aigpu_mla_run(void* handle, const aigpu_mla_shape* shape,
                                 const float* q, const float* latent, const float* pe,
                                 const float* kv_b_proj, const uint32_t* pages, float* y) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      if (!shape) {
        return fail(AIGPU_FLASH_INVALID, "missing latent geometry");
      }
      LatentRequest request;
      Status status = LatentRequest::plan(*shape, request);
      if (status != Status::ok) {
        return finish("latent shape", {status, Stage::validate});
      }
      LatentExecution launch;
      return finish("latent attention", launch.run(current, request,
                                                     {q, latent, pe, kv_b_proj, pages, y}));
    });
  });
}

#endif

#ifdef AIGPU_FLASH_ENABLE_MOE

namespace expert_api = aigpu::moe::experts::native;

extern "C" int32_t aigpu_moe_requirements(const aigpu_moe_shape* shape, aigpu_moe_sizes* sizes) {
  return protect([&]() -> int32_t {
    if (!shape || !sizes) {
      return fail(AIGPU_FLASH_INVALID, "expected expert geometry and size destination");
    }
    expert_api::Request request;
    auto status = expert_api::Request::build(*shape, request);
    if (status == aigpu::kernels::Status::ok) {
      *sizes = request.dimensions();
    }
    return finish("expert shape", {status, aigpu::moe::Stage::validate});
  });
}

extern "C" int32_t aigpu_moe_run(void* handle, const aigpu_moe_shape* shape,
                                 const aigpu_moe_arrays* arrays) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      if (!shape || !arrays) {
        return fail(AIGPU_FLASH_INVALID, "missing expert geometry or arrays");
      }
      expert_api::Request request;
      auto status = expert_api::Request::build(*shape, request);
      if (status != aigpu::kernels::Status::ok) {
        return finish("expert shape", {status, aigpu::moe::Stage::validate});
      }
      expert_api::Execution launch;
      return finish("experts", launch.run(current.engine(), current.capacity(), request, *arrays));
    });
  });
}

extern "C" int32_t aigpu_moe_host(const aigpu_moe_shape* shape,
                                  const aigpu_moe_arrays* arrays, uint32_t workers) {
  return protect([&]() -> int32_t {
    if (!shape || !arrays) {
      return fail(AIGPU_FLASH_INVALID, "missing expert geometry or arrays");
    }
    expert_api::Request request;
    auto status = expert_api::Request::build(*shape, request);
    if (status != aigpu::kernels::Status::ok) {
      return finish("expert shape", {status, aigpu::moe::Stage::validate});
    }
    expert_api::HostExecution host;
    return finish("host experts", host.run(request, *arrays, workers));
  });
}

namespace expert_training = aigpu::moe::training;

extern "C" int32_t aigpu_moe_train_requirements(const aigpu_moe_shape* shape,
                                                const aigpu_moe_training* settings,
                                                aigpu_moe_training_sizes* sizes) {
  return protect([&]() -> int32_t {
    if (!shape || !settings || !sizes) {
      return fail(AIGPU_FLASH_INVALID, "expected expert training geometry and size destination");
    }
    expert_training::Plan plan;
    auto status = expert_training::Plan::build(*shape, *settings, plan);
    if (status == aigpu::kernels::Status::ok) {
      *sizes = plan.sizes();
    }
    return finish("expert training shape", {status, aigpu::moe::Stage::validate});
  });
}

extern "C" int32_t aigpu_moe_train(void* handle, const aigpu_moe_shape* shape,
                                   const aigpu_moe_arrays* arrays,
                                   const aigpu_moe_training* settings,
                                   const aigpu_moe_derivatives* derivatives) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      if (!shape || !settings || !arrays || !derivatives) {
        return fail(AIGPU_FLASH_INVALID, "missing expert training geometry or arrays");
      }
      expert_training::Plan plan;
      auto status = expert_training::Plan::build(*shape, *settings, plan);
      if (status != aigpu::kernels::Status::ok) {
        return finish("expert training shape", {status, aigpu::moe::Stage::validate});
      }
      expert_training::Bindings bound(*arrays, *derivatives);
      expert_training::Training launch;
      return finish("expert training", launch.run(current.engine(), current.capacity(), plan, bound));
    });
  });
}

extern "C" int32_t aigpu_moe_train_host(const aigpu_moe_shape* shape,
                                        const aigpu_moe_arrays* arrays,
                                        const aigpu_moe_training* settings,
                                        const aigpu_moe_derivatives* derivatives,
                                        uint32_t workers) {
  return protect([&]() -> int32_t {
    if (!shape || !settings || !arrays || !derivatives) {
      return fail(AIGPU_FLASH_INVALID, "missing expert training geometry or arrays");
    }
    expert_training::Plan plan;
    auto status = expert_training::Plan::build(*shape, *settings, plan);
    if (status != aigpu::kernels::Status::ok) {
      return finish("expert training shape", {status, aigpu::moe::Stage::validate});
    }
    expert_training::Bindings bound(*arrays, *derivatives);
    expert_training::HostTraining host;
    return finish("host expert training", host.run(plan, bound, workers));
  });
}

#endif

#ifdef AIGPU_FLASH_ENABLE_OPERATORS

namespace op_api = aigpu::blas::operators;

extern "C" int32_t aigpu_op_requirements(const aigpu_op_shape* shape, aigpu_op_sizes* sizes) {
  return protect([&]() -> int32_t {
    if (!shape || !sizes) {
      return fail(AIGPU_FLASH_INVALID, "expected operator geometry and size destination");
    }
    op_api::Plan plan;
    auto status = op_api::Plan::build(*shape, plan);
    if (status == op_api::Status::ok) {
      *sizes = plan.sizes();
    }
    return finish("operator shape", {status, op_api::Stage::validate});
  });
}

extern "C" int32_t aigpu_op_run(void* handle, const aigpu_op_shape* shape,
                                const aigpu_op_arrays* arrays) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      if (!shape || !arrays) {
        return fail(AIGPU_FLASH_INVALID, "missing operator geometry or arrays");
      }
      op_api::Plan plan;
      auto status = op_api::Plan::build(*shape, plan);
      if (status != op_api::Status::ok) {
        return finish("operator shape", {status, op_api::Stage::validate});
      }
      return finish("operator", op_api::run(current.engine(), current.capacity(), plan, {*arrays}));
    });
  });
}

extern "C" int32_t aigpu_op_host(const aigpu_op_shape* shape, const aigpu_op_arrays* arrays,
                                 uint32_t workers) {
  return protect([&]() -> int32_t {
    if (!shape || !arrays) {
      return fail(AIGPU_FLASH_INVALID, "missing operator geometry or arrays");
    }
    op_api::Plan plan;
    auto status = op_api::Plan::build(*shape, plan);
    if (status != op_api::Status::ok) {
      return finish("operator shape", {status, op_api::Stage::validate});
    }
    return finish("host operator", op_api::host(plan, {*arrays}, workers));
  });
}

#endif

#ifdef AIGPU_FLASH_ENABLE_CE

namespace ce_api = aigpu::dnn::objectives::native;

extern "C" int32_t aigpu_ce_requirements(const aigpu_ce_shape* shape, aigpu_ce_sizes* sizes) {
  return protect([&]() -> int32_t {
    if (!shape || !sizes) {
      return fail(AIGPU_FLASH_INVALID, "expected classification geometry and size destination");
    }
    return finish("classification shape", ce_api::requirements(*shape, *sizes));
  });
}

extern "C" int32_t aigpu_ce_host(const aigpu_ce_shape* shape, const aigpu_ce_arrays* arrays,
                                 uint32_t workers) {
  return protect([&]() -> int32_t {
    if (!shape || !arrays) {
      return fail(AIGPU_FLASH_INVALID, "missing classification geometry or arrays");
    }
    return finish("host classification", ce_api::host(*shape, *arrays, workers));
  });
}

extern "C" int32_t aigpu_ce_run(void* handle, const aigpu_ce_shape* shape,
                                const aigpu_ce_arrays* arrays) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      if (!shape || !arrays) {
        return fail(AIGPU_FLASH_INVALID, "missing classification geometry or arrays");
      }
      return finish("classification", ce_api::run(current.engine(), current.capacity(), *shape, *arrays));
    });
  });
}

#endif

#ifdef AIGPU_FLASH_ENABLE_ATTENTION

namespace attn_api = aigpu::flash::attention;

extern "C" int32_t aigpu_attn_requirements(const aigpu_attn_shape* shape, aigpu_attn_sizes* sizes) {
  return protect([&]() -> int32_t {
    if (!shape || !sizes) {
      return fail(AIGPU_FLASH_INVALID, "expected attention geometry and size destination");
    }
    return finish("attention shape", attn_api::requirements(*shape, *sizes));
  });
}

extern "C" int32_t aigpu_attn_host(const aigpu_attn_shape* shape, const aigpu_attn_arrays* arrays,
                                   uint32_t workers) {
  return protect([&]() -> int32_t {
    if (!shape || !arrays) {
      return fail(AIGPU_FLASH_INVALID, "missing attention geometry or arrays");
    }
    return finish("host attention", attn_api::host(*shape, *arrays, workers));
  });
}

extern "C" int32_t aigpu_attn_run(void* handle, const aigpu_attn_shape* shape,
                                  const aigpu_attn_arrays* arrays) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      if (!shape || !arrays) {
        return fail(AIGPU_FLASH_INVALID, "missing attention geometry or arrays");
      }
      return finish("attention", attn_api::run(current.engine(), current.capacity(), *shape, *arrays));
    });
  });
}

#endif

#ifdef AIGPU_FLASH_ENABLE_OPTIM

namespace opt_api = aigpu::dnn::optim::native;

extern "C" int32_t aigpu_opt_requirements(const aigpu_opt_shape* shape,
                                          const aigpu_opt_group* groups, aigpu_opt_sizes* sizes) {
  return protect([&]() -> int32_t {
    if (!shape || !groups || !sizes) {
      return fail(AIGPU_FLASH_INVALID, "expected optimizer shape, groups and size destination");
    }
    return finish("optimizer shape", opt_api::requirements(*shape, {groups, shape->groups}, *sizes));
  });
}

extern "C" int32_t aigpu_opt_host(const aigpu_opt_shape* shape, const aigpu_opt_group* groups,
                                  const aigpu_opt_arrays* arrays, uint32_t workers) {
  return protect([&]() -> int32_t {
    if (!shape || !groups || !arrays) {
      return fail(AIGPU_FLASH_INVALID, "missing optimizer shape, groups or arrays");
    }
    return finish("host optimizer", opt_api::host(*shape, {groups, shape->groups}, *arrays, workers));
  });
}

extern "C" int32_t aigpu_opt_run(void* handle, const aigpu_opt_shape* shape,
                                 const aigpu_opt_group* groups, const aigpu_opt_arrays* arrays) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      if (!shape || !groups || !arrays) {
        return fail(AIGPU_FLASH_INVALID, "missing optimizer shape, groups or arrays");
      }
      return finish("optimizer", opt_api::run(current.engine(), current.capacity(), *shape,
                                               {groups, shape->groups}, *arrays));
    });
  });
}

extern "C" int32_t aigpu_opt_advance(const aigpu_opt_scaling* policy, uint32_t skipped,
                                     aigpu_opt_scale_state* state) {
  return protect([&]() -> int32_t {
    if (!policy || !state) {
      return fail(AIGPU_FLASH_INVALID, "missing loss scale policy or state");
    }
    return finish("loss scale", opt_api::advance(*policy, skipped, *state));
  });
}

#endif

#ifdef AIGPU_FLASH_ENABLE_DELAYED

namespace q_api = aigpu::quant::delayed::native;

extern "C" int32_t aigpu_q_requirements(const aigpu_q_shape* shape, aigpu_q_sizes* sizes) {
  return protect([&]() -> int32_t {
    if (!shape || !sizes) {
      return fail(AIGPU_FLASH_INVALID, "expected quantization shape and size destination");
    }
    return finish("quantization shape", q_api::requirements(*shape, *sizes));
  });
}

extern "C" int32_t aigpu_q_host(const aigpu_q_shape* shape, const aigpu_q_arrays* arrays,
                                uint32_t workers) {
  return protect([&]() -> int32_t {
    if (!shape || !arrays) {
      return fail(AIGPU_FLASH_INVALID, "missing quantization shape or arrays");
    }
    return finish("host quantization", q_api::host(*shape, *arrays, workers));
  });
}

extern "C" int32_t aigpu_q_run(void* handle, const aigpu_q_shape* shape,
                               const aigpu_q_arrays* arrays) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      if (!shape || !arrays) {
        return fail(AIGPU_FLASH_INVALID, "missing quantization shape or arrays");
      }
      return finish("quantization", q_api::run(current.engine(), current.capacity(), *shape, *arrays));
    });
  });
}

#endif

#ifdef AIGPU_FLASH_ENABLE_PACKED

namespace mm_api = aigpu::blas::packed::native;

extern "C" int32_t aigpu_mm_requirements(const aigpu_mm_shape* shape, aigpu_mm_sizes* sizes) {
  return protect([&]() -> int32_t {
    if (!shape || !sizes) {
      return fail(AIGPU_FLASH_INVALID, "expected packed linear shape and size destination");
    }
    return finish("packed linear shape", mm_api::requirements(*shape, *sizes));
  });
}

extern "C" int32_t aigpu_mm_host(const aigpu_mm_shape* shape, const aigpu_mm_arrays* arrays,
                                 uint32_t workers) {
  return protect([&]() -> int32_t {
    if (!shape || !arrays) {
      return fail(AIGPU_FLASH_INVALID, "missing packed linear shape or arrays");
    }
    return finish("host packed linear", mm_api::host(*shape, *arrays, workers));
  });
}

extern "C" int32_t aigpu_mm_run(void* handle, const aigpu_mm_shape* shape,
                                const aigpu_mm_arrays* arrays) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      if (!shape || !arrays) {
        return fail(AIGPU_FLASH_INVALID, "missing packed linear shape or arrays");
      }
      return finish("packed linear", mm_api::run(current.engine(), current.capacity(), *shape, *arrays));
    });
  });
}

#endif

#ifdef AIGPU_FLASH_ENABLE_EMBEDDING

namespace emb_api = aigpu::dnn::embedding::native;

extern "C" int32_t aigpu_emb_requirements(const aigpu_emb_shape* shape, aigpu_emb_sizes* sizes) {
  return protect([&]() -> int32_t {
    if (!shape || !sizes) {
      return fail(AIGPU_FLASH_INVALID, "expected embedding shape and size destination");
    }
    return finish("embedding shape", emb_api::requirements(*shape, *sizes));
  });
}

extern "C" int32_t aigpu_emb_host(const aigpu_emb_shape* shape, const aigpu_emb_arrays* arrays,
                                  uint32_t workers) {
  return protect([&]() -> int32_t {
    if (!shape || !arrays) {
      return fail(AIGPU_FLASH_INVALID, "missing embedding shape or arrays");
    }
    return finish("host embedding", emb_api::host(*shape, *arrays, workers));
  });
}

extern "C" int32_t aigpu_emb_run(void* handle, const aigpu_emb_shape* shape,
                                 const aigpu_emb_arrays* arrays) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      if (!shape || !arrays) {
        return fail(AIGPU_FLASH_INVALID, "missing embedding shape or arrays");
      }
      return finish("embedding", emb_api::run(current.engine(), current.capacity(), *shape, *arrays));
    });
  });
}

#endif

#ifdef AIGPU_FLASH_ENABLE_QKV

namespace qkv_api = aigpu::dnn::qkv::native;

extern "C" int32_t aigpu_qkv_requirements(const aigpu_qkv_shape* shape, aigpu_qkv_sizes* sizes) {
  return protect([&]() -> int32_t {
    if (!shape || !sizes) {
      return fail(AIGPU_FLASH_INVALID, "expected QKV shape and size destination");
    }
    return finish("QKV shape", qkv_api::requirements(*shape, *sizes));
  });
}

extern "C" int32_t aigpu_qkv_host(const aigpu_qkv_shape* shape, const aigpu_qkv_arrays* arrays,
                                  uint32_t workers) {
  return protect([&]() -> int32_t {
    if (!shape || !arrays) {
      return fail(AIGPU_FLASH_INVALID, "missing QKV shape or arrays");
    }
    return finish("host QKV", qkv_api::host(*shape, *arrays, workers));
  });
}

extern "C" int32_t aigpu_qkv_run(void* handle, const aigpu_qkv_shape* shape,
                                 const aigpu_qkv_arrays* arrays) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      if (!shape || !arrays) {
        return fail(AIGPU_FLASH_INVALID, "missing QKV shape or arrays");
      }
      return finish("QKV", qkv_api::run(current.engine(), current.capacity(), *shape, *arrays));
    });
  });
}

#endif

#ifdef AIGPU_FLASH_ENABLE_LM

namespace lm_api = aigpu::dnn::lm::native;

extern "C" int32_t aigpu_lm_requirements(const aigpu_lm_shape* shape, aigpu_lm_sizes* sizes) {
  return protect([&]() -> int32_t {
    if (!shape || !sizes) {
      return fail(AIGPU_FLASH_INVALID, "expected LM head shape and size destination");
    }
    return finish("LM head shape", lm_api::requirements(*shape, *sizes));
  });
}

extern "C" int32_t aigpu_lm_host(const aigpu_lm_shape* shape, const aigpu_lm_arrays* arrays,
                                 uint32_t workers) {
  return protect([&]() -> int32_t {
    if (!shape || !arrays) {
      return fail(AIGPU_FLASH_INVALID, "missing LM head shape or arrays");
    }
    return finish("host LM head", lm_api::host(*shape, *arrays, workers));
  });
}

extern "C" int32_t aigpu_lm_run(void* handle, const aigpu_lm_shape* shape,
                                const aigpu_lm_arrays* arrays) {
  return protect([&]() {
    return with_session(handle, [&](Session& current) {
      if (!shape || !arrays) {
        return fail(AIGPU_FLASH_INVALID, "missing LM head shape or arrays");
      }
      return finish("LM head", lm_api::run(current.engine(), current.capacity(), *shape, *arrays));
    });
  });
}

#endif

#ifdef AIGPU_FLASH_ENABLE_FFN

namespace ffn_api = aigpu::dnn::ffn::native;

extern "C" int32_t aigpu_ffn_requirements(const aigpu_ffn_shape* shape, aigpu_ffn_sizes* sizes) {
  return operator_sizes("feed-forward shape", shape, sizes, ffn_api::requirements);
}

extern "C" int32_t aigpu_ffn_host(const aigpu_ffn_shape* shape, const aigpu_ffn_arrays* arrays,
                                  uint32_t workers) {
  return operator_host("host feed-forward", shape, arrays, workers, ffn_api::host);
}

extern "C" int32_t aigpu_ffn_run(void* handle, const aigpu_ffn_shape* shape,
                                 const aigpu_ffn_arrays* arrays) {
  return operator_run("feed-forward", handle, shape, arrays, ffn_api::run);
}

#endif

#ifdef AIGPU_FLASH_ENABLE_SSM

namespace ssm_api = aigpu::dnn::ssm::native;

extern "C" int32_t aigpu_ssm_requirements(const aigpu_ssm_shape* shape, aigpu_ssm_sizes* sizes) {
  return operator_sizes("selective scan shape", shape, sizes, ssm_api::requirements);
}

extern "C" int32_t aigpu_ssm_host(const aigpu_ssm_shape* shape, const aigpu_ssm_arrays* arrays,
                                  uint32_t workers) {
  return operator_host("host selective scan", shape, arrays, workers, ssm_api::host);
}

extern "C" int32_t aigpu_ssm_run(void* handle, const aigpu_ssm_shape* shape,
                                 const aigpu_ssm_arrays* arrays) {
  return operator_run("selective scan", handle, shape, arrays, ssm_api::run);
}

#endif
