# SPDX-License-Identifier: Apache-2.0
"""Opt-in separate-process CCL and DistributedDataParallel training check."""

from datetime import timedelta
import faulthandler
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import torch
from torch import nn
from torch.nn.parallel import DistributedDataParallel
import torch.distributed as dist
from torch.multiprocessing import spawn

import aigpu_torch
from aigpu_torch import distributed as backend


def compare(value, expected, *, exact=True):
    tolerances = dict(atol=0, rtol=0) if exact else dict(atol=3e-6, rtol=2e-5)
    torch.testing.assert_close(value.detach().cpu(), expected.detach().cpu(), **tolerances)


def flat_transfers(rank, device):
    x = torch.arange(6, dtype=torch.float32).reshape(3, 2)
    value = (x + rank).to(device)
    pending = dist.all_reduce(value, async_op=True)
    if not pending.wait() or not pending.is_success():
        raise RuntimeError("all-reduce did not complete")
    compare(pending.get_future().wait()[0], 2 * x + 1)
    dist.broadcast(value, src=1)
    dist.reduce(value, dst=1, op=dist.ReduceOp.MAX)
    outputs = [torch.empty_like(value) for _ in range(2)]
    dist.all_gather(outputs, value)
    for output in outputs:
        compare(output, 2 * x + 1)

    source = (x + 100 * rank).to(device)
    gathered = torch.empty(6, 2, device=device)
    dist.all_gather_into_tensor(gathered, source)
    compare(gathered, torch.cat((x, x + 100)))
    dist.reduce_scatter_tensor(value, gathered)
    compare(value, 2 * (x + 100 * rank))
    dist.reduce_scatter(value, list(gathered.chunk(2)))
    compare(value, 2 * (x + 100 * rank))

    destinations = [torch.empty_like(value) for _ in range(2)] if rank == 1 else None
    dist.gather(source, dst=1, gather_list=destinations)
    if destinations is not None:
        compare(destinations[0], x)
        compare(destinations[1], x + 100)
        destinations.reverse()
    dist.scatter(value, src=1, scatter_list=destinations)
    compare(value, x + 100 * (1 - rank))

    counts = ((1, 2), (3, 0))
    result = torch.empty(4 if rank == 0 else 2, 2, device=device)
    dist.all_to_all_single(result, source, [r[rank] for r in counts], list(counts[rank]))
    compare(result, torch.cat((x[:1], x + 100)) if rank == 0 else x[1:])
    inputs = [(x + rank * 100 + 10 * j).to(device) for j in range(2)]
    dist.all_to_all(outputs, inputs)
    for j, tensor in enumerate(outputs):
        compare(tensor, x + 100 * j + 10 * rank)
    dist.barrier()


def messages(rank, device):
    peer = 1 - rank
    payload = torch.arange(6, dtype=torch.float32).reshape(2, 3)
    value = (payload + 10 * rank).to(device)
    result = torch.empty_like(value)
    jobs = dist.batch_isend_irecv([
        dist.P2POp(dist.isend, value, peer, tag=70),
        dist.P2POp(dist.irecv, result, peer, tag=70),
    ])
    for job in jobs:
        job.wait()
    compare(result, payload + 10 * peer)
    if rank == 0:
        dist.send(value, dst=1, tag=10)
        origin = dist.recv(result, tag=20)
        if origin != 1:
            raise AssertionError("wrong wildcard source")
        compare(result, payload + 4)
    else:
        if dist.recv(result, src=0, tag=10) != 0:
            raise AssertionError("wrong explicit source")
        compare(result, payload)
        dist.isend(result + 4, dst=0, tag=20).wait()
    dist.barrier()


def network():
    return nn.Sequential(nn.Linear(5, 9), nn.Tanh(), nn.Linear(9, 3))


def update(rank, device):
    # Rank 1 deliberately begins with different parameters. Check both
    # constructor synchronization and subsequent averaged gradients.
    torch.manual_seed(9871)
    reference = network()
    torch.manual_seed(9871 + rank)
    model = network().to(device)
    wrapped = DistributedDataParallel(model, device_ids=None, gradient_as_bucket_view=True)
    optimizer = torch.optim.SGD(wrapped.parameters(), lr=.1, momentum=.7, foreach=False)
    baseline = torch.optim.SGD(reference.parameters(), lr=.1, momentum=.7, foreach=False)
    paired = tuple(zip(model.parameters(), reference.parameters(), strict=True))
    for actual, expected in paired:
        compare(actual, expected)
    generator = torch.Generator().manual_seed(512)
    inputs = torch.randn(12, 5, generator=generator)
    targets = inputs.sin()[:, :3]
    losses = []
    for _ in range(5):
        optimizer.zero_grad(set_to_none=True)
        baseline.zero_grad(set_to_none=True)
        loss = (reference(inputs) - targets).square().mean()
        losses.append(loss.item())
        loss.backward()
        # Two microbatches per rank, average only on the second backward.
        local_x = inputs.chunk(2)[rank].chunk(2)
        local_y = targets.chunk(2)[rank].chunk(2)
        with wrapped.no_sync():
            diff = wrapped(local_x[0].to(device)) - local_y[0].to(device)
            (.5 * diff.square().mean()).backward()
        diff = wrapped(local_x[1].to(device)) - local_y[1].to(device)
        (.5 * diff.square().mean()).backward()
        for actual, expected in paired:
            compare(actual.grad, expected.grad, exact=False)
        optimizer.step()
        baseline.step()
        for actual, expected in paired:
            compare(actual, expected, exact=False)
            actual_state = optimizer.state[actual]
            expected_state = baseline.state[expected]
            compare(actual_state["momentum_buffer"], expected_state["momentum_buffer"], exact=False)
    if losses[-1] >= losses[0]:
        raise AssertionError("reference loss did not decrease")
    print(json.dumps(dict(rank=rank, device=device, optimizer_steps=len(losses),
                          reference_losses=losses)), flush=True)


def subgroup(rank):
    subset = dist.new_group(ranks=[1], backend="aigpu", timeout=timedelta(seconds=30),
                            group_desc="worker only")
    if rank == 1:
        if subset.group_name == dist.group.WORLD.group_name or subset.group_desc != "worker only":
            raise AssertionError("subgroup identity")
        if dist.get_world_size(subset) != 1 or dist.get_rank(subset) != 0:
            raise AssertionError("subgroup rank remapping")
        value = torch.tensor(-2., device="aigpu:1")
        dist.all_reduce(value, group=subset)
        compare(value, torch.tensor(-2.))
        dist.destroy_process_group(subset)
    dist.barrier()


def worker(rank, path):
    faulthandler.dump_traceback_later(150, exit=True)
    try:
        aigpu_torch.register(devices=2, memory_bytes=1 << 26)
        backend.register()
        backend.register()
        dist.init_process_group("aigpu", rank=rank, world_size=2, store=dist.FileStore(path, 2),
                                timeout=timedelta(seconds=60), pg_options=backend.Settings(history=8))
        try:
            group = dist.group.WORLD
            if dist.get_backend() != "aigpu" or not isinstance(group, backend.ProcessGroupAIGPU):
                raise AssertionError("unexpected PyTorch backend")
            for device in ("cpu", f"aigpu:{rank}"):
                flat_transfers(rank, device)
                messages(rank, device)
                update(rank, device)
            subgroup(rank)
            stats = group.stats()
            group._wait_for_pending_works()
            peers = group.peer_stats()
            if peers["completed"] != 8 or peers["failed"] or not peers["traffic_bytes"]:
                raise AssertionError(peers)
            print(json.dumps(dict(rank=rank, peers=peers), sort_keys=True), flush=True)
            if (stats["completed"] != stats["submitted"] or not stats["traffic_bytes"]
                    or stats["failed"] or len(group.history()) != 8):
                raise AssertionError(stats)
            print(json.dumps(stats, sort_keys=True), flush=True)
        finally:
            dist.destroy_process_group()
        if not group.stats()["closed"]:
            raise AssertionError("torch.distributed left the process group open")
    finally:
        faulthandler.cancel_dump_traceback_later()


def main():
    with TemporaryDirectory(dir=Path.cwd()) as temp:
        spawn(worker, args=(str(Path(temp, "store")),), nprocs=2, join=True)


if __name__ == "__main__":
    main()
