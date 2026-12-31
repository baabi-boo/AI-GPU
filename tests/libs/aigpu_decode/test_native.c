// SPDX-License-Identifier: Apache-2.0
#include "aigpu_dnn/decode/native.h"

#include <assert.h>
#include <float.h>
#include <math.h>
#include <stdio.h>

static void greedy(void) {
  float x[] = {0, 1, 1, 0, 2, 1, 0, 1, 2, 0, 1, 1, 3, 0, 0};
  uint32_t t = 5, count, length, labels[5];
  float rank;
  aigpu_decode_shape s = {1, 5, 3, 0, 2, AIGPU_CTC_LOGITS, AIGPU_DECODE_GREEDY,
                          0, 0, 1, 0, 0, 1, 0, 0, 0};
  aigpu_decode_arrays a = {.scores = x, .input_lengths = &t, .counts = &count,
                           .lengths = &length, .labels = labels, .rank_scores = &rank};
  assert(!aigpu_decode_host(&s, &a, 3));
  assert(count == 1 && length == 3);
  assert(labels[0] == 1 && labels[1] == 1 && labels[2] == 0);
  assert(labels[3] == 2 && labels[4] == 2 && rank < 0);
  t = 0;
  assert(!aigpu_decode_host(&s, &a, 1));
  assert(count == 1 && !length && !rank);
  assert(labels[0] == 2 && labels[4] == 2);
  t = 6;
  assert(aigpu_decode_host(&s, &a, 1));
  assert(count == 1 && !rank && labels[4] == 2);
}

static void prefixes(void) {
  uint32_t t = 3, count, lengths[4], labels[12];
  float x[6] = {0}, ranks[4], transition[] = {0, 0, 0, 5};
  aigpu_decode_shape s = {1, 3, 2, 0, 0, AIGPU_CTC_LOGITS, AIGPU_DECODE_PREFIX,
                          0, 4, 4, 1, 0, 1, 0, 0, 0};
  aigpu_decode_arrays a = {.scores = x, .input_lengths = &t, .counts = &count,
                           .lengths = lengths, .labels = labels, .rank_scores = ranks};
  assert(!aigpu_decode_host(&s, &a, 1));
  // Of the eight raw paths six collapse to [1], one to []
  // and [1,0,1] contributes a second instance of the label.
  assert(count == 3 && lengths[0] == 1 && !lengths[1] && lengths[2] == 2 && !lengths[3]);
  assert(ranks[0] == (float)log(.75) && ranks[1] == (float)log(.125) && ranks[1] == ranks[2]);
  assert(labels[0] == 1 && !labels[1] && labels[6] && labels[7] && !labels[8]);
  s.flags = AIGPU_DECODE_TRANSITION;
  a.transition = transition;
  s.bonus = -.25f;
  assert(!aigpu_decode_host(&s, &a, 2));
  assert(count == 3 && lengths[0] == 2 && ranks[0] == (float)(4.5+log(.125)));
  s.threshold = .5f;
  assert(!aigpu_decode_host(&s, &a, 2));
  assert(count == 1 && lengths[0] == 2);
  assert(!lengths[1] && !ranks[1]);
}

static void constrained(void) {
  float x[] = {-2, -1, -3, -4, -5, -6, -7, -8};
  uint32_t t = 4, n = 2, target[] = {1, 1};
  uint32_t first[] = {0, 3}, end[] = {1, 4};
  uint32_t count, length, labels[4], alignment[4], starts[4], stops[4];
  float rank, frames[4], viterbi, likelihood;
  aigpu_decode_shape s = {1, 4, 2, 2, 0, AIGPU_CTC_LOG_PROBS, AIGPU_DECODE_FORCED,
                          AIGPU_DECODE_WINDOWS | AIGPU_DECODE_TIMESTAMPS, 0, 1, 0, 2, 1, 0, 0, 0};
  aigpu_decode_arrays a = {x, &t, NULL, NULL, target, &n, first, end, &count, &length,
                           labels, &rank, alignment, frames, starts, stops, &viterbi, &likelihood};
  for (s.stride = 1; s.stride <= t; ++s.stride) {
    assert(!aigpu_decode_host(&s, &a, 2));
    assert(count == 1 && length == 2 && labels[0] == 1 && labels[1] == 1);
    assert(starts[0] == 0 && stops[0] == 1 && starts[1] == 3 && stops[1] == 4);
    assert(alignment[0] == 1 && !alignment[1] && !alignment[2] && alignment[3] == 1);
    assert(frames[0] == -1 && frames[1] == -3 && frames[2] == -5 && frames[3] == -8);
    assert(viterbi == -17 && rank == viterbi && likelihood == rank);
  }
  s.stride = 1;
  end[0] = 0;
  assert(aigpu_decode_host(&s, &a, 1));
  assert(stops[1] == 4 && rank == -17);
  s.flags |= AIGPU_DECODE_ALLOW_MISSING;
  assert(!aigpu_decode_host(&s, &a, 1));
  assert(!count && !length && !stops[1] && !rank && !likelihood);
  target[1] = UINT32_MAX;
  assert(aigpu_decode_host(&s, &a, 1));
}

static void late_failure(void) {
  uint32_t t[] = {1, 2}, count[2] = {9, 9}, lengths[2] = {9, 9}, labels[4] = {9, 9, 9, 9};
  float x[] = {-1, 0, -FLT_MAX, -FLT_MAX}, ranks[] = {42, 42};
  aigpu_decode_shape s = {2, 2, 1, 0, 0, AIGPU_CTC_LOG_PROBS, AIGPU_DECODE_GREEDY,
                          0, 0, 1, 0, 0, 1, 0, 0, 0};
  aigpu_decode_arrays a = {.scores = x, .input_lengths = t, .counts = count, .lengths = lengths,
                           .labels = labels, .rank_scores = ranks};
  assert(aigpu_decode_host(&s, &a, 2));
  assert(count[0] == 9 && lengths[1] == 9 && labels[3] == 9 && ranks[0] == 42);
  t[1] = 1;
  a.counts = t;
  assert(aigpu_decode_host(&s, &a, 2));
  a.counts = count;
  assert(aigpu_decode_host(&s, &a, 0));
  assert(aigpu_decode_run(NULL, &s, &a));
  assert(!aigpu_decode_host(&s, &a, 2));
  assert(count[0] == 1 && !lengths[1] && !labels[3] && ranks[1] == -FLT_MAX);
  aigpu_decode_sizes sizes;
  assert(!aigpu_decode_requirements(&s, &sizes));
  assert(!sizes.trie_nodes && !sizes.checkpoint_rows && !sizes.traceback_bytes);
  assert(sizes.row_elements == 2 && sizes.path_elements == 4);
  s.kind = AIGPU_CTC_PROJECTED;
  assert(aigpu_decode_requirements(&s, &sizes));
  assert(sizes.path_elements == 4);
}

int main(void) {
  greedy();
  prefixes();
  constrained();
  late_failure();
  puts("C17 greedy collapse, prefix merging, repeated-label alignment and transaction guards passed");
  return 0;
}
