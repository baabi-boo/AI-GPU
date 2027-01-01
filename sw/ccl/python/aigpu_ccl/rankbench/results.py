# SPDX-License-Identifier: Apache-2.0
"""Validate the private per-process observations, then publish a single experiment report."""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
import math

from .._util import integer
from ..checkpoint import Assignment
from ..transport import Traffic
from . import exchange, scoring, telemetry
from .continuity import Boundary
from .input import decode, encode, record

FORMAT = "aigpu.rankbench.v1"


def _require(predicate, reason):
    if not predicate:
        raise ValueError(f"inconsistent experiment report: {reason}")


def _sum(rows, key):
    return sum(row[key] for row in rows)


def _stages(plan):
    yield "restore" if plan.first_update else "initialize"
    yield from ("before_state", "before_evaluate", "before_answers")
    if plan.updates:
        yield from ("train", "after_state", "after_evaluate", "after_answers", "save")
    yield "verify"


def _counts(name, workers, first, iterations):
    """Every native call must be covered once on all participating ranks."""
    calls = workers[0]["calls"]
    _require(calls >= iterations, f"{name} iteration count")
    for worker in workers:
        _require(worker["first"] == first and worker["calls"] == calls, f"{name} sequence numbers")
        _require(worker["signature_bytes"] == workers[0]["signature_bytes"], f"{name} signatures")
        wall = worker["wall"]
        _require(wall["count"] == iterations, f"{name} measurements")
        _require(0 <= wall["min_ns"] <= wall["p50_ns"] <= wall["p95_ns"] <= wall["max_ns"],
                 f"{name} latency distribution")
        _require(iterations * wall["min_ns"] <= wall["total_ns"] <= iterations * wall["max_ns"],
                 f"{name} total time")
    traffic = [worker["traffic"] for worker in workers]
    totals = {field.name: _sum(traffic, field.name) for field in fields(Traffic)}
    for suffix in ("bytes", "frames", "payload"):
        _require(totals["sent_" + suffix] == totals["received_" + suffix], f"{name} socket {suffix}")
    totals.update(calls=calls, first=first, signature_bytes=workers[0]["signature_bytes"],
                  native_sum_ns=_sum(workers, "native_ns"),
                  owner_wall=telemetry.distribution(row["wall"]["total_ns"] for row in workers))
    return totals


def _operations(plan, entries):
    kinds = tuple(_stages(plan))
    first = 1
    summary = {}
    for entry in entries:
        _require(entry["operations"].keys() == set(kinds), "unexpected operation list")
    for name in kinds:
        records = [entry["operations"][name] for entry in entries]
        iterations = plan.updates if name == "train" else 1
        measurement = _counts(name, records, first, iterations)
        first += measurement["calls"]
        summary[name] = measurement
    return {
        "calls": first - 1,
        "wire_bytes": _sum(summary.values(), "sent_bytes"),
        "frames": _sum(summary.values(), "sent_frames"),
        "data_payload": _sum(summary.values(), "sent_payload"),
        "operations": summary,
    }


def _routes(local, training=False):
    """Requests are counted after source deduplication and before owner deduplication."""
    for key in ("context", "candidate") if training else ("context",):
        _require(_sum(local, key + "_issued") == _sum(local, key + "_requests"), key + " routes")
    _require(_sum(local, "context_items") == _sum(local, "context_occurrences"), "context routing")
    _require(_sum(local, "candidates_received") == _sum(local, "candidates_sent"), "retrieval slots")
    for entry in local:
        _require(0 <= entry["context_fetches"] <= entry["context_requests"] <= entry["context_occurrences"],
                 "context owner coalescing")
        _require(0 <= entry["context_issued"] <= entry["context_items"], "context source coalescing")
        if training:
            candidates = entry["owner_occurrences"] - entry["context_occurrences"]
            fetched = entry["owner_fetches"] - entry["context_fetches"]
            _require(0 <= fetched <= entry["candidate_requests"] <= candidates, "candidate owner coalescing")
            _require(0 <= entry["candidate_issued"] <= entry["targets"] + entry["negatives"],
                     "candidate source coalescing")


def _evaluation(name, plan, entries, result, trainer, updates, cutoffs):
    local = [entry[name] for entry in entries]
    _routes(local)
    for owner, report in zip(plan.owners, local, strict=True):
        _require((report["start"], report["stop"]) == (owner.validation_start, owner.validation_stop),
                 f"{name} validation source interval")
        _require(report["products"] == owner.validation_products, f"{name} owner scan size")
        _require(report["rounds"] == plan.validation_rounds, f"{name} retrieval batches")
    quality = result["quality"]
    _require(result["updates"] == updates, f"{name} update boundary")
    _require(tuple(quality["policy"]["cutoffs"]) == cutoffs, f"{name} retrieval cutoffs")
    all_rows, new, repeat = quality["groups"]
    _require((all_rows["name"], new["name"], repeat["name"]) == ("all", "new", "repeat"),
             "validation cohorts")
    _require(all_rows["queries"] == trainer.sessions.validation == new["queries"] + repeat["queries"],
             f"{name} holdout count")
    _require(all_rows["cutoffs"][-1]["catalog"]["positions"] == _sum(local, "impressions"),
             f"{name} catalog position count")
    return Boundary(**result["boundary"])


def _training(plan, trainer, entries, training):
    local = [entry["activity"] for entry in entries]
    for owner, work in zip(plan.owners, local, strict=True):
        _require(work["targets"] == owner.targets, "learning source assignment")
        _require(work["learning_products"] == owner.learning_products, "learning owner products")
        width = trainer.table.width * trainer.table.scalar.width
        _require(work["logical_reads"] == work["owner_fetches"] * width, "embedding row reads")
    total = {field.name: _sum(local, field.name) for field in fields(telemetry.Activity)}
    _routes(local, training=True)
    if not plan.updates:
        _require(training is None and not any(total.values()), "updates in a read-only phase")
        return total
    _require(training["first"]["updates"] == plan.first_update + 1, "first optimizer step")
    _require(training["last"]["updates"] == plan.next_update, "last optimizer step")
    _require(math.isfinite(training["mean_loss"]) and training["mean_loss"] >= 0, "mean loss")
    occurrences = 0
    for field in ("targets", "context_items", "negatives"):
        _require(total[field] == training["counts"][field], "global " + field)
        occurrences += total[field]
    _require(occurrences == total["owner_occurrences"], "lookup multiplicities")
    _require(training["row_updates"] <= total["owner_fetches"] <= occurrences, "sparse coalescing")
    return total


def _catalog(ticket, plan, vault, trainer, data):
    number = ticket.expected + int(bool(plan.updates))
    serial = ticket.generation + int(bool(plan.updates))
    _require((data["revision"], data["generation"]) == (number, serial), "catalog cursor")
    catalog = vault.catalog()
    catalog.guard(serial)
    _require(catalog.latest == number, "tip revision")
    entry = catalog.lookup()
    _require(entry.kind == "sparse" and entry.label == data["label"] == trainer.label(plan.next_update),
             "checkpoint label")
    for key, amount in (("manifest_bytes", entry.manifest_bytes), ("checkpoint_bytes", entry.bytes),
                        ("optimizer_bytes", entry.logical)):
        _require(data[key] == amount, key)
    return catalog, vault.inspect(number, generation=serial)


def _files(plan, entries, record, result, expected):
    if plan.first_update:
        _require(len(expected) == len(entries), "missing restore estimate")
        for report, estimate in zip(entries, expected, strict=True):
            _require(report["recovery"] == telemetry.recovery(estimate), "restore cost prediction")
        _require(sum(cost.logical for cost in expected) == record.logical, "restored optimizer size")
    if plan.updates:
        for report, owner, part in zip(entries, plan.owners, record.parts, strict=True):
            _require(report["written"] == part.stored <= owner.uncompressed_part_bytes,
                     "published file size")
            _require(part.logical == owner.optimizer_bytes, "owner state size")
    verified = [entry["verification"] for entry in entries]
    distribution = Assignment(record, len(entries))
    for task, row in zip(distribution.tasks, verified, strict=True):
        _require(task.owners == tuple(row["files"]), "verification owners")
        _require((row["frames"], row["logical"], row["stored"]) == (task.frames, task.logical, task.stored),
                 "verification work")
        _require(0 <= row["compressed"] <= row["frames"], "compressed frame count")
    _require(_sum(verified, "frames") == result["checkpoint_frames"], "verified frame count")
    _require(_sum(verified, "compressed") == result["compressed_frames"], "verified compressed count")
    _require(_sum(verified, "stored") == record.stored, "verified file size")
    return {
        "input_files": sum(len(item.files) for item in expected),
        "input_bytes": sum(item.bytes for item in expected),
        "decoded_bytes": sum(item.decoded for item in expected),
        "extra_decoded_bytes": sum(item.excess for item in expected),
        "input_frames": sum(item.selected for item in expected),
        "published_bytes": result["checkpoint_bytes"] if plan.updates else 0,
        "pending_removals": sum(entry.get("cleanup_pending", 0) for entry in entries),
    }


def _members(directory, ticket, plan, job):
    rows = []
    agreed = None
    seen = set()
    for rank, (worker, owner) in enumerate(zip(job.workers, plan.owners, strict=True)):
        row = exchange.collect(directory, rank)
        _require(worker.success and worker.rank == row["rank"] == rank, "worker identity")
        _require(worker.pid == row["pid"] and worker.pid not in seen, "process identity")
        seen.add(worker.pid)
        _require(row["trainer"] == ticket.trainer_id and row["epoch"] == ticket.epoch,
                 "experiment identity")
        _require(row["interval"] == [owner.start, owner.stop], "table ownership")
        result = row.pop("agreed")
        if rank:
            _require(encode(result) == encode(agreed), "workers disagree on the global result")
        else:
            agreed = result
        rows.append({"pid": worker.pid, "rank": rank, **row["local"]})
    return agreed, rows


def group(directory, ticket, plan, job, study, trainer, vault, expected):
    """Accept only observations matching the preflight, worker exits and published catalog."""
    data, entries = _members(directory, ticket, plan, job)
    catalog, manifest = _catalog(ticket, plan, vault, trainer, data)
    if plan.updates:
        _require(manifest.encoding == study.encoding, "published encoding")
    files = _files(plan, entries, manifest, data, expected)
    start = _evaluation("before", plan, entries, data["before"], trainer, plan.first_update, study.cutoffs)
    if ticket.boundary:
        _require(ticket.boundary == start, "continuity with the requested checkpoint")
    if plan.updates:
        _evaluation("after", plan, entries, data["after"], trainer, plan.next_update, study.cutoffs)
    activity = _training(plan, trainer, entries, data["training"])
    installation = scoring.validate(study, plan, entries, data)
    _require(installation == ticket.installation, "actual owner deployment")
    totals = _operations(plan, entries)
    data.update(totals, owner_activity=activity, workers=entries, epoch=ticket.epoch, files=files,
                elapsed_ns=job.elapsed_ns, earliest=catalog.earliest, retained_bytes=catalog.bytes)
    return data


@dataclass(frozen=True, slots=True)
class Result:
    """One verified experiment with a restart cursor and repeatable JSON export."""

    updates: int
    revision: int
    generation: int
    boundary: Boundary
    _document: str

    def json(self):
        return self._document

    def as_dict(self):
        return decode(self._document)


def assemble(study, program, vault, phases, elapsed_ns):
    final = phases[-1]
    boundary = Boundary(**final.get("after", final["before"])["boundary"])
    summaries = [row["training"] for row in phases if row["training"] is not None]
    targets = sum(row["counts"]["targets"] for row in summaries)
    total = math.fsum(row["mean_loss"] * row["counts"]["targets"] for row in summaries)
    summary = {
        "targets": targets,
        "mean_loss": total / targets if targets else None,
        "elapsed_ns": elapsed_ns,
        "job_sum_ns": _sum(phases, "elapsed_ns"),
        "wire_bytes": _sum(phases, "wire_bytes"),
        "calls": _sum(phases, "calls"),
        "frames": _sum(phases, "frames"),
        "published_bytes": sum(row["files"]["published_bytes"] for row in phases),
        "checkpoint_reads": sum(row["files"]["input_bytes"] for row in phases),
    }
    owners = scoring.summarize(phases)
    if owners:
        summary["scoring"] = owners
    cursor = {
        "updates": program.next_update,
        "generation": final["generation"],
        "revision": final["revision"],
        "boundary": asdict(boundary),
        "vault_id": vault.identity.hex(),
        "trainer_id": program.trainer_id,
    }
    body = {"format": FORMAT, "study": record(study), "plan": program.as_dict(),
            "phases": phases, "summary": summary, "cursor": cursor}
    return Result(program.next_update, final["revision"], final["generation"], boundary, encode(body))
