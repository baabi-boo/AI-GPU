# Paged beam search

Use beam search to rank alternative continuations of a single prompt.
The [decoder](b2_serving.md) computes the prompt once. Siblings share
the prompt and their common history, including a partial tail page until
the next write. Only the last sampled token of each continuing branch
enters the next model call. Ranking, history and termination run on the
host, including when [RV64 attention](b2_serving.md) is enabled.

## Run a search

Set `checkpoint` to the local checkpoint directory. The example needs a
vocabulary of at least nine tokens and at least eleven input positions.
Use IDs from that checkpoint's tokenizer for a real prompt.

```python
from aigpu_serve import Decoder, ModelOptions, Request, Sampling
from aigpu_serve.beam import BeamOptions, BeamSearch, reserve

with Decoder.open(checkpoint, options=ModelOptions(page_size=4)) as model:
    req = Request("text", (1, 4, 6, 5, 8), Sampling(
        max_tokens=7, eos=model.config.eos, top_logprobs=3))
    policy = BeamOptions(width=4, results=2, length_penalty=.7,
                         prefill_chunk=4, decode_batch=3, audit=True)
    capacity = reserve(model, req, policy)
    streamed = []
    with BeamSearch(model, req, policy) as search:
        while not search.done:
            event = search.step()
            streamed.extend(event.tokens)
        answer = search.result
    assert tuple(streamed) == answer.best.tokens
    assert answer.usage.peak_pages <= capacity.pages
    for path in answer.items:
        print(path.tokens, path.score, path.finish)
    print(answer.usage)
```

For a blocking call use `beam_search(model, req, policy)` from
`aigpu_serve.beam`. Both interfaces support `adapters=bank` with the
[local decoder](b2_serving_live.md). All branches keep the same version
of a selected adapter even when the catalog changes mid-search.
Use the context manager when taking individual steps. It releases the
cache and the adapter pin even when the caller stops reading early.
Successful completion releases them before returning the final event.

Only **stable** tokens appear in the event stream. Each event contains
the newly shared visible prefix of every remaining contender, including
already completed candidates, or the winner's remaining suffix on the
last step. An empty event can mean the leading choices still disagree.
Stop markers are withheld. A deadline or model failure ends the entire
search. The caller should discard partial output on failure.

## Ranking

Each branching step applies the request's bias, repetition rules,
token graph, minimum length and filters. Search uses log probabilities
directly, including finite scores whose exponentials underflow. A zero
temperature uses untempered model log probabilities, as in greedy
reporting. Use width one for greedy decoding. There is no random draw.
A path with no legal token is pruned. Losing every path without a
completion raises an invalid request error.

- Continuing candidates compete by cumulative log probability, then
  parent rank and token ID. The per-parent shortlist keeps up to
  `width` leading edges plus the best `width` continuing edges if
  necessary. Multiple stop IDs cannot displace every continuation.
- A stop or length candidate qualifies only in the first `width` ranks
  at its depth. Its final score divides cumulative log probability by
  generated length raised to `length_penalty`. Length includes the
  terminating tokens and excludes the prompt. Final ties use the full
  generated ID sequence.
- `tokens` and `visible` omit the matched stop sequence. `ids` and
  `choices` include it. `parents` records the zero-based predecessor
  rank at every depth. The result can have fewer than `results` entries
  when too few paths survive. Search can miss a globally optimal path
  if an earlier depth pruned its prefix.

`stopping="bound"` stops only when all live paths score strictly below
the requested cutoff even if every future token has log probability
zero and the length is optimal. A tie keeps searching. `"never"`
continues until no live path remains. `"enough"` stops after filling
the finished beam and can sacrifice a better later answer.

## Memory and verification

`reserve` checks the model's page limit before allocating. For width
`w` and more than one generated token, reserve full prompt pages once
and all remaining pages for `w` branches at the maximum input length.
The final prediction is never an input. A partial page shared by two or
more parents can also remain live for rollback while a packed append
copies it. There are at most `floor(w / 2)` such groups. One-token
requests need only the prompt. The decode microbatch controls model
row count independently of the number of live hypotheses.

`kv_bytes` limits the arena. `score_bytes` budgets one logits batch
plus per-row filtering and sorting scratch. `history_items` limits
logical history, penalty and choice records. These budgets exclude
model parameters, Python object overhead, backend buffers and model
activations. `usage.calls` counts packed forwards. A native backend
can launch a separate operation for every sequence in a single forward.

Run from a configured build with the [serving import path](b2_serving.md).
The first command includes a cache-independent enumeration oracle,
stop and constraint cases, adapter replacement and error injection.
The optional second command creates random local Transformers models
and compares generated IDs and scores. Add `--parallel` for the
[host mesh](b2_parallel.md) or `--latent-cache` for compressed
DeepSeek projections. Neither requires a downloaded checkpoint.
The final command needs a matched RV64 runtime, library and image.

```sh
python3 -B -W error -m unittest discover -s "$SRC/tests/python/aigpu_serve" -p test_beam.py
python3 -B "$SRC/tests/python/aigpu_serve/beam_reference.py"
VORTEX_DRIVER=simx VORTEX_CP_POLL_TIMEOUT_S=60 \
  python3 -B "$SRC/tests/python/aigpu_serve/beam_simx.py" "$LIBRARY" "$IMAGE"
```
