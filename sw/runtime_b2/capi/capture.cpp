// SPDX-License-Identifier: Apache-2.0
#include "graph.hpp"

using namespace aigpu::b2;
using namespace aigpu::b2::capi;

aigpuResult aigpuCaptureBegin(aigpuStream origin, aigpuCapture* capture) {
  return invoke([&] {
    Output<CaptureBuilder> result(capture);
    result.emplace(*get<Stream>(origin));
  });
}

aigpuResult aigpuCaptureSubmit(aigpuCapture capture, aigpuStream stream, aigpuCommand command,
                               aigpuNode* node) {
  return create<Node>(node, [&] {
    return Edit<Capture>(capture)->submit(*get<Stream>(stream), *get<Command>(command));
  });
}

aigpuResult aigpuCaptureRecord(aigpuCapture capture, aigpuStream stream, aigpuNode* marker) {
  return create<Node>(marker, [&] {
    return Edit<Capture>(capture)->record(*get<Stream>(stream));
  });
}

aigpuResult aigpuCaptureWait(aigpuCapture capture, aigpuStream stream, aigpuNode marker,
                             aigpuNode* node) {
  return create<Node>(node, [&] {
    return Edit<Capture>(capture)->wait(*get<Stream>(stream), *get<Node>(marker));
  });
}

aigpuResult aigpuCaptureBarrier(aigpuCapture capture, size_t count, const aigpuStream* streams,
                                aigpuNode* node) {
  return create<Node>(node, [&] {
    return Edit<Capture>(capture)->barrier(objects<Stream>(count, streams, 4096));
  });
}

aigpuResult aigpuCaptureFinish(aigpuCapture capture, aigpuGraph* graph) {
  return invoke([&] {
    // All resources for the new handle must exist before finishing the
    // capture. Moving a finished graph into this builder cannot fail.
    static_assert(std::is_nothrow_constructible_v<GraphBuilder, Graph&&>);
    Output<GraphBuilder> result(graph);
    result.emplace(Edit<Capture>(capture)->finish());
  });
}

aigpuResult aigpuCaptureActive(aigpuCapture capture, uint32_t* active) {
  return invoke([&] {
    output(active) = Edit<Capture>(capture)->active();
  });
}

aigpuResult aigpuCaptureAbort(aigpuCapture capture) {
  return invoke([&] {
    Edit<Capture>(capture)->abort();
  });
}
