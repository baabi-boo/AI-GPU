# SPDX-License-Identifier: Apache-2.0
"""CTC objectives, independent path enumeration, controls and budgets."""

import itertools
import unittest

import torch
import torch.nn.functional as F

from aigpu_torch.kernels import Budget, KernelError, ResourceError, Session
from aigpu_torch.speech import Batching, CTC, CTCLoss, Transcript, checkpoint_stride, ctc_loss
from ctc_roundtrip import reference, run
from kernel_case import KernelCase, LIBRARY


def paths(sequence, bounds, scores, blank):
    rows = []
    weights = []
    frames, classes = scores.shape
    for path in itertools.product(range(classes), repeat=frames):
        pos = -1
        previous = blank
        for t, symbol in enumerate(path):
            if symbol != blank:
                if symbol != previous:
                    pos += 1
                if pos >= len(sequence) or sequence[pos] != symbol:
                    break
                start, stop = bounds[pos]
                if not start <= t < stop:
                    break
            previous = symbol
        else:
            if pos + 1 == len(sequence):
                ids = torch.tensor(path)
                rows.append(F.one_hot(ids, classes).float())
                weights.append(scores.gather(1, ids[:, None]).sum())
    if not weights:
        return None
    w = torch.stack(weights)
    return -w.logsumexp(0), torch.einsum("p,ptc->tc", w.softmax(0), torch.stack(rows))


class Transcripts(unittest.TestCase):
    def test_stride(self):
        for count in range(1, 1200):
            k = checkpoint_stride(count)
            def rows(n):
                return (count + n - 1) // n + max(2, n - 1)
            self.assertEqual(k, min(range(1, count + 1), key=rows))
        # 65535 * 65537 equals the full count. Both this stride and
        # 65536 require the same total rows, so take the smaller.
        self.assertEqual(checkpoint_stride(2**32 - 1), 65535)

    def test_limits(self):
        for n in (0, 2**32, True, 3., -1):
            with self.assertRaises(ValueError):
                checkpoint_stride(n)
        for arguments in (dict(blank=-1), dict(scale=0.), dict(kind="projected", cap=2.),
                          dict(stride=0), dict(reduction="median"), dict(kind="prob"),
                          dict(cap=float("inf")), dict(zero_infinity=1)):
            with self.assertRaises((ValueError, TypeError)):
                CTC(**arguments)

    def test_integer_metadata(self):
        for dtype in (torch.int32, torch.int64, torch.uint32):
            labels = torch.tensor([1, 4, 6, 6], dtype=dtype)
            lengths = torch.tensor([0, 1, 3], dtype=dtype)
            t = Transcript.concatenated(labels, lengths)
            self.assertEqual(t.labels.tolist(), [[0] * 3, [1, 0, 0], [4, 6, 6]])
            self.assertEqual(t.minimum_frames().tolist(), [0, 1, 4])
            self.assertIs(t.to("cpu"), t)
            labels.fill_(0)
            lengths.fill_(0)
            self.assertEqual(t.labels[-1].tolist(), [4, 6, 6])
            self.assertEqual(t.lengths.tolist(), [0, 1, 3])

    def test_window_bounds(self):
        labels = torch.tensor([[1, 1], [2, 1], [-1, -1], [1, 2]])
        first = torch.tensor([[1, 0], [2, 4], [-2, -4], [2, 2]])
        stop = torch.tensor([[2, 3], [4, 5], [-1, -1], [3, 4]])
        t = Transcript.padded(labels, torch.tensor([2, 2, 0, 2]), first=first, stop=stop)
        self.assertEqual(t.minimum_frames().tolist(), [-1, 5, 0, 4])
        self.assertEqual(t.labels[2].tolist(), [0, 0])
        self.assertEqual(t.first[2].tolist(), [0, 0])

    def test_metadata_failures(self):
        seq = torch.tensor([1, 2])
        for constructor in (
                lambda: Transcript.padded(seq),
                lambda: Transcript.padded(seq.unsqueeze(0), torch.tensor([3])),
                lambda: Transcript.concatenated(seq, torch.tensor([1])),
                lambda: Transcript.concatenated(seq, torch.tensor([2]), first=seq),
                lambda: Transcript.concatenated(seq, torch.tensor([2**32 - 1])),
                lambda: Transcript.padded(seq.float()[None]),
                lambda: Transcript.padded(torch.tensor([[-1]])),
                lambda: Transcript.padded(torch.tensor([[2**32]])),
                lambda: Transcript.rows([[3], [1, 2]], max_slots=3),
                lambda: Transcript.rows([[True]]),
                lambda: Transcript.rows([])):
            with self.assertRaises(ValueError):
                constructor()

    def test_empty_transcript_budget(self):
        labels = torch.empty(0, dtype=torch.long)
        lengths = torch.zeros(1, dtype=torch.int32).expand(24)
        with self.assertRaisesRegex(ValueError, "slot budget"):
            Transcript.padded(labels.view(1, 0).expand(24, 0), max_slots=23)
        with self.assertRaisesRegex(ValueError, "slot budget"):
            Transcript.rows([[]] * 24, max_slots=23)
        from unittest.mock import patch
        with patch("aigpu_torch.speech.transcript._canonical", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "slot budget"):
                Transcript.concatenated(labels, lengths, max_slots=23)
        t = Transcript.concatenated(labels, lengths, max_slots=24)
        self.assertEqual(t.batch, 24)


class Objectives(KernelCase):
    def test_roundtrip(self):
        run(self.session)

    def test_weighted(self):
        targets = Transcript.rows([[2, 3, 2], [2, 2], []])
        lengths = torch.tensor([6, 4, 2])
        for reduce in ("none", "sum", "mean", "batch_mean"):
            spec = CTC(blank=1, reduction=reduce, scale=.7, cap=2.)
            sources = dict(scores=torch.randn(3, 4, 6).transpose(1, 2).requires_grad_(),
                           bias=torch.randn(4, requires_grad=True),
                           weights=torch.tensor([1.25, 0., .3], requires_grad=True))
            self.compare(sources,
                         lambda **kw: reference(spec, transcript=targets, lengths=lengths, **kw),
                         lambda **kw: spec(self.session, targets=targets, input_lengths=lengths, **kw))

    def test_pytorch_module(self):
        lengths = torch.tensor([6, 4])
        sizes = torch.tensor([3, 2])
        for target in (torch.tensor([1, 1, 2, 2, 1]), torch.tensor([[1, 1, 2], [2, 1, -1]])):
            mod = CTCLoss(self.session, reduction="none")
            self.assertIn("reduction=none", repr(mod))
            self.assertEqual(dict(mod.state_dict()), {})
            self.compare(dict(x=torch.randn(6, 2, 3).log_softmax(-1).requires_grad_()),
                         lambda x: F.ctc_loss(x, target, lengths, sizes, reduction="none"),
                         lambda x: mod(x, target, lengths, sizes))

    def test_single(self):
        labels = torch.tensor([1, 3])
        args = labels, torch.tensor(4), torch.tensor(2)
        output = self.compare(dict(x=torch.randn(5, 4).log_softmax(-1).requires_grad_()),
                              lambda x: F.ctc_loss(x, *args, reduction="none"),
                              lambda x: ctc_loss(self.session, x, *args, reduction="none"))
        self.assertFalse(output.shape)

    def test_exhaustive_windows(self):
        scores = torch.randn(1, 5, 3).log_softmax(-1).requires_grad_()
        for ids, windows in [([1, 2], [(0, 2), (2, 4)]), ([1, 1], [(0, 1), (2, 5)]),
                             ([1], [(2, 3)]), ([2, 1, 2], [(0, 5)] * 3)]:
            t = Transcript.concatenated(torch.tensor(ids), torch.tensor([len(ids)]),
                                        first=torch.tensor([start for start, _ in windows]),
                                        stop=torch.tensor([end for _, end in windows]))
            expected, posterior = paths(ids, windows, scores[0], 0)
            for stride in (1, 2, 3, 4, 5, None):
                spec = CTC(kind="log_probs", reduction="sum", stride=stride)
                result = spec.occupancy(self.session, scores, t)
                self.check_close(result.loss, expected)
                self.check_close(result.posterior[0], posterior)
                self.check_close(torch.autograd.grad(result.loss, scores)[0][0], -posterior)

    def test_zero_frame_lengths(self):
        scores = torch.randn(2, 4, 3, requires_grad=True)
        lengths = torch.tensor([0, 3])
        targets = Transcript.rows([[], []])
        spec = CTC(reduction="none")
        loss, posterior = spec.occupancy(self.session, scores, targets, lengths)
        self.check_close(loss, reference(spec, scores, targets, lengths))
        self.assertEqual(float(posterior[1, :, 0].sum()), 3.)
        self.assertEqual(int(posterior[0].count_nonzero()), 0)
        loss.sum().backward()
        self.assertEqual(int(scores.grad[0].count_nonzero()), 0)

    def test_impossible(self):
        scores = torch.randn(2, 4, 3, requires_grad=True)
        targets = Transcript.rows([[2, 2], [1, 1]])
        lengths = torch.tensor([4, 2])
        with self.assertRaises(KernelError):
            CTC()(self.session, scores, targets, lengths)
        spec = CTC(zero_infinity=True)
        loss, posterior = spec.occupancy(self.session, scores, targets, lengths)
        self.check_close(loss, reference(spec, scores, targets, lengths))
        loss.backward()
        self.assertFalse(scores.grad[1].any())
        self.assertFalse(posterior[1].any())

    def test_half_precision(self):
        for dtype in (torch.float16, torch.bfloat16):
            scores = torch.randn(2, 4, 3).to(dtype).requires_grad_()
            t = Transcript.rows([[1], [2]])
            loss = CTC()(self.session, scores, t)
            self.assertEqual(loss.dtype, torch.float32)
            self.check_close(loss, reference(CTC(), scores, t, torch.tensor([4, 4])))
            loss.backward()
            self.assertEqual(scores.grad.dtype, dtype)

    def test_weight_only(self):
        t = Transcript.rows([[1]])
        x = torch.randn(1, 4, 2)
        w = torch.tensor([0.], requires_grad=True)
        measured = CTC().estimate(self.session, x, t, weights=w)
        CTC()(self.session, x, t, weights=w).backward()
        self.assertEqual(self.session.calls()[1].footprint, measured)
        self.check_close(w.grad[0], CTC()(self.session, x, t))

    def test_budget(self):
        x = torch.randn(2, 30, 20)
        t = Transcript.rows([[1, 3], [2]])
        spec = CTC()
        estimate = spec.estimate(self.session, x, t, posterior=True)
        with Session(LIBRARY, budget=Budget(staging_bytes=estimate.staging - 1)) as session:
            with self.assertRaises(ResourceError):
                spec.occupancy(session, x, t)
            self.assertEqual(session.stats()["attempted"], 0)
            spec(session, x, t)

    def test_invalid(self):
        x = torch.randn(1, 3, 4)
        good = Transcript.rows([[1]])
        for t in (Transcript.rows([[0]]), Transcript.rows([[4]])):
            with self.assertRaises(KernelError):
                CTC()(self.session, x, t)
        for fn in (
                lambda: CTC(blank=4)(self.session, x, good),
                lambda: CTC()(self.session, x, good, torch.tensor([-1])),
                lambda: CTC()(self.session, x, good, torch.tensor([2**32 + 2])),
                lambda: CTC()(self.session, x, good, weights=torch.ones(2)),
                lambda: CTC(kind="projected")(self.session, x, good, bias=torch.ones(4)),
                lambda: CTC(stride=4)(self.session, x, good)):
            with self.assertRaises(ValueError):
                fn()


class Batches(KernelCase):
    def test_reduction_range(self):
        scores = torch.tensor([[[0., -2.e38]], [[0., -2.e38]]], device=self.device, requires_grad=True)
        labels = Transcript.rows([[1], [1]])
        groups = Batching(1)
        for reduction in ("mean", "batch_mean"):
            spec = CTC(kind="log_probs", reduction=reduction)
            loss = groups.loss(self.session, spec, scores, labels)
            full = spec(self.session, scores, labels)
            self.check_close(loss, full)
            self.check_close(torch.autograd.grad(loss, scores)[0], torch.autograd.grad(full, scores)[0])
        with self.assertRaises(OverflowError):
            groups.loss(self.session, CTC(kind="log_probs", reduction="sum"), scores, labels)

    def test_optimal_partition(self):
        for order in ("frames", "targets", "work", "given"):
            for _ in range(12):
                frames, sizes = torch.randint(0, 10, (7,)), torch.randint(0, 4, (7,))
                p = Batching(4, max_frames=18, max_cells=72, order=order)
                layout = p.partition(frames, sizes, classes=5)
                flat = [i for g in layout.groups for i in g.rows]
                self.assertEqual(sorted(flat), list(range(7)))
                self.assertEqual([flat[i] for i in layout.restore], list(range(7)))
                self.assertLessEqual(layout.peak_frames, p.max_frames)
                self.assertLessEqual(layout.peak_cells, p.max_cells)
                possible = []
                for bits in itertools.product((False, True), repeat=6):
                    edges = [0, *(i + 1 for i, v in enumerate(bits) if v), 7]
                    value = 0
                    for start, end in zip(edges, edges[1:]):
                        idx = flat[start:end]
                        t = max(1, int(frames[idx].max()))
                        u = 2 * int(sizes[idx].max()) + 1
                        total = len(idx) * t
                        if len(idx) > p.max_batch or total > p.max_frames or total * u > p.max_cells:
                            break
                        value += total * (5 + u)
                    else:
                        possible.append((len(edges) - 1, value))
                self.assertEqual(min(possible), (len(layout.groups), layout.cells + 5 * layout.frames))

    def test_group_gradients(self):
        labels = Transcript.rows([[2], [2, 1, 2], [], [3, 2], [1], []])
        lengths = torch.tensor([1, 8, 0, 5, 3, 0])
        p = Batching(2, max_frames=12, max_cells=60)
        for reduction in ("mean", "sum", "batch_mean", "none"):
            spec = CTC(scale=1.3, reduction=reduction, stride=7)
            args = dict(scores=torch.randn(6, 8, 4, requires_grad=True), weights=torch.rand(6, requires_grad=True),
                        bias=torch.randn(4, requires_grad=True))
            self.compare(args, lambda **kw: spec(self.session, targets=labels, input_lengths=lengths, **kw),
                         lambda **kw: p.loss(self.session, spec, targets=labels, input_lengths=lengths, **kw))

    def test_preflight_and_occupancy(self):
        labels = Transcript.rows([[1], [2], [3, 1], [2, 2]])
        lengths = torch.tensor([2, 9, 3, 4])
        scores = torch.randn(4, 9, 4, requires_grad=True, device=self.device)
        p = Batching(2)
        spec = CTC()
        plan = p.estimate(self.session, spec, scores, labels, lengths, posterior=True)
        self.assertEqual(self.session.calls(), ())
        observed = p.loss(self.session, spec, scores, labels, lengths, posterior=True)
        observed.loss.backward()
        totals = self.session.stats()
        self.assertGreater(plan.partition.padding, 0)
        self.assertEqual(totals["completed"], plan.calls)
        self.assertEqual(totals["peak_staging"], plan.peak_staging)
        self.assertEqual(totals["peak_device"], plan.peak_device)
        self.assertEqual(totals["input_bytes"] + totals["output_bytes"], plan.traffic)
        expected = spec.occupancy(self.session, scores, labels, lengths)
        self.check_close(observed.posterior, expected.posterior)
        self.check_close(observed.loss, expected.loss)
        with Session(LIBRARY, budget=Budget(staging_bytes=plan.peak_staging - 1)) as limited:
            with self.assertRaises(ResourceError):
                p.loss(limited, spec, scores, labels, lengths, posterior=True)
            self.assertEqual(limited.calls(), ())

    def test_windows(self):
        targets = Transcript.padded(torch.tensor([[1], [0], [1]]), torch.tensor([1, 0, 1]),
                                    first=torch.tensor([[1], [0], [2]]), stop=torch.tensor([[2], [0], [4]]))
        scores = torch.randn(3, 4, 2)
        lengths = torch.tensor([2, 0, 4])
        spec = CTC()
        plan = Batching(1)
        with torch.inference_mode():
            expected = spec.occupancy(self.session, scores, targets, lengths)
            actual = plan.loss(self.session, spec, scores, targets, lengths, posterior=True)
            self.check_close(actual.loss, expected.loss)
            self.check_close(actual.posterior, expected.posterior)

    def test_bad_inputs(self):
        p = Batching(2, max_frames=5)
        with self.assertRaises(ResourceError):
            p.partition(torch.tensor([6]), torch.tensor([1]))
        with self.assertRaises(ValueError):
            p.partition(torch.tensor([1]), torch.tensor([1, 2]))
        with self.assertRaises(ValueError):
            p.loss(self.session, CTC(), torch.randn(1, 3, 4), Transcript.rows([[1]]), torch.tensor([4]))
        self.assertEqual(self.session.calls(), ())
