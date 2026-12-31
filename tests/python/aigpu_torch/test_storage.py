# SPDX-License-Identifier: Apache-2.0
import gc
import io

import torch
from device_case import DeviceCase


class Storage(DeviceCase):
    def test_all_scalar_types(self):
        for dtype in (torch.uint8, torch.int8, torch.int16, torch.int32, torch.int64, torch.bool,
                      torch.float16, torch.bfloat16, torch.float32, torch.float64,
                      torch.uint16, torch.uint32, torch.uint64, torch.float8_e4m3fn, torch.float8_e5m2):
            with self.subTest(dtype=dtype):
                source = torch.arange(12).reshape(3, 4).to(dtype)
                x = source.to("aigpu")
                self.assertEqual(x.dtype, dtype)
                self.assertEqual(x.device, torch.device("aigpu:0"))
                self.assertTrue(torch.equal(x.cpu().view(torch.uint8), source.view(torch.uint8)))

    def test_scalar_fill_and_conversion(self):
        x = torch.tensor(8., device="aigpu")
        self.assertEqual(x.item(), 8.)
        target = torch.empty(3, 3, dtype=torch.int32, device="aigpu")
        self.assertIs(target.fill_(x), target)
        self.same_data(target, torch.full((3, 3), 8, dtype=torch.int32))
        target.fill_(torch.tensor(4.))
        self.assertEqual(int(target[0, 1]), 4)
        with self.assertRaises(RuntimeError):
            target.fill_(torch.ones((), device="aigpu:1"))
        target.zero_()
        self.assertEqual(int(target[0, 1]), 0)
        self.assertGreaterEqual(self.api.counters()["host.scalar"], 3)

    def test_unusual_strides_survive_device_copy(self):
        data = torch.arange(42, dtype=torch.float32).view(6, 7).t()
        before = self.api.memory_allocated()
        x = data.to("aigpu", non_blocking=True)
        self.assertEqual(x.stride(), (1, 7))
        self.assertEqual(self.api.memory_allocated(), before + 168)
        y = x[1:5:2, 1:5]
        self.assertEqual(y.storage_offset(), 8)
        self.assertEqual(y.stride(), (2, 7))
        self.assertEqual(x.untyped_storage().data_ptr(), y.untyped_storage().data_ptr())
        y.fill_(-5)
        data[1:5:2, 1:5].fill_(-5)
        self.same_data(x, data)
        other = y.to("aigpu:1", non_blocking=True)
        self.same_data(other, data[1:5:2, 1:5], index=1)
        other.zero_()
        self.same_data(x, data)
        self.assertEqual(self.api.counters(1)["copy.local_bytes"], 32)
        self.assertEqual(self.api.counters(0)["copy.upload_bytes"], 168)
        self.assertEqual(self.api.counters(0)["copy.synchronous_hint"], 1)
        del x
        self.assertEqual(self.api.memory_allocated(), before + 168)
        self.same_data(y, data[1:5:2, 1:5])
        del y
        self.assertEqual(self.api.memory_allocated(), before)

    def test_layout_formats(self):
        for shape, fmt in (((2, 3, 4, 5), torch.channels_last),
                           ((2, 4, 3, 5, 2), torch.channels_last_3d)):
            x = torch.empty(shape, device="aigpu", memory_format=fmt)
            self.assertTrue(x.is_contiguous(memory_format=fmt))
            y = torch.randn(shape)
            x.copy_(y)
            self.same_data(x, y)
            self.assertEqual(x.stride(), x.clone().stride())
            self.assertEqual(x.contiguous().stride(), y.stride())
        with self.assertRaises(RuntimeError):
            torch.empty((2, 3), device="aigpu", memory_format=torch.channels_last)

    def test_read_only_expansion_and_aliasing(self):
        x = torch.tensor([1., 2., 3., 4.], device="aigpu")
        repeated = x[:1].expand(4)
        self.same_data(repeated, torch.ones(4))
        with self.assertRaises(RuntimeError):
            repeated.copy_(torch.arange(4))
        with self.assertRaises(RuntimeError):
            x[1:].copy_(x[:-1])
        x.copy_(x)
        x.copy_(x.view(-1))
        self.same_data(x, torch.arange(1., 5.))
        x[::2].copy_(x[1::2])
        self.same_data(x, torch.tensor([2., 2., 4., 4.]))

    def test_copy_broadcast_and_empty_strided(self):
        x = torch.empty_strided((5, 3), (1, 7), device="aigpu", dtype=torch.float64)
        self.assertEqual(x.untyped_storage().nbytes(), 19 * 8)
        x.copy_(torch.tensor([42, 51, 74], dtype=torch.int32))
        target = torch.tensor([42., 51., 74.], dtype=torch.float64).expand(5, 3)
        self.same_data(x, target)
        self.same_data(x.unfold(0, 3, 1), target.unfold(0, 3, 1))
        self.same_data(x.flatten(), target.reshape(-1))
        bad = torch.empty(7, 2)
        with self.assertRaises(RuntimeError):
            x.copy_(bad)
        self.same_data(x, target)

    def test_set_storage(self):
        source = torch.arange(9, device="cpu", dtype=torch.int32).to("aigpu")
        ref = torch.empty(0, device="aigpu", dtype=source.dtype)
        ref.set_(source.untyped_storage(), 2, [3], [2])
        self.same_data(ref, torch.tensor([2, 4, 6], dtype=source.dtype))
        ref.fill_(5)
        self.assertEqual(source[2].item(), 5)
        ref.set_(source.untyped_storage())
        self.same_data(ref, source.cpu())
        ref.set_(source[1::3])
        self.assertEqual(ref.storage_offset(), 1)
        self.assertEqual(ref.stride(), (3,))
        with self.assertRaises(RuntimeError):
            ref.set_(source.to("aigpu:1"))
        with self.assertRaises(RuntimeError):
            ref.set_(source.untyped_storage(), -1, [1], [1])
        ref.set_()
        self.assertEqual(ref.numel(), 0)
        self.assertEqual(source[2].item(), 5)

    def test_empty_tensor_charges_no_storage(self):
        before = self.api.memory_stats()
        x = torch.ones(2, 0, 5, device="aigpu")
        self.same_data(x, torch.zeros(2, 0, 5))
        self.assertEqual(x.untyped_storage().nbytes(), 0)
        self.assertEqual(self.api.memory_stats()["allocations"], before["allocations"])
        x.resize_(3)
        x.fill_(4)
        self.same_data(x, torch.full((3,), 4.))
        x.resize_(0)
        self.assertEqual(x.untyped_storage().nbytes(), 12)

    def test_invalid_storage_requests(self):
        x = torch.empty(4, device="aigpu")
        with self.assertRaises(RuntimeError):
            torch.as_strided(x, (2,), (4,))
        with self.assertRaises(RuntimeError):
            torch.empty_strided((4,), (-1,), device="aigpu")
        with self.assertRaises(RuntimeError):
            torch.empty((3,), device="aigpu", dtype=torch.complex64)
        with self.assertRaises(RuntimeError):
            torch.empty((-1,), device="aigpu")
        with self.assertRaises(RuntimeError):
            torch.empty((1 << 62, 2), device="aigpu")
        with self.assertRaises(RuntimeError):
            torch.empty((2,), device="aigpu:3")
        self.assertEqual(self.api.current_device(), 0)

    def test_budget_transaction(self):
        gc.collect()
        device = 1
        before = self.api.memory_stats(device)
        self.addCleanup(self.api.set_memory_limit, before["limit"], device)
        self.api.set_memory_limit(before["allocated"] + 50, device)
        x = torch.arange(5, dtype=torch.float32).to("aigpu:1")
        alias = x[2:]
        p = x.data_ptr()
        with self.assertRaises(torch.OutOfMemoryError):
            x.resize_(10)
        with self.assertRaises(torch.OutOfMemoryError):
            torch.empty((31,), dtype=torch.uint8, device="aigpu:1")
        with self.assertRaises(RuntimeError):
            self.api.set_memory_limit(19, device)
        self.assertEqual(self.api.memory_stats(1)["denied"], before["denied"] + 2)
        self.assertEqual(x.data_ptr(), p)
        self.assertEqual(x.size(), (5,))
        self.same_data(alias, torch.arange(2., 5.), index=1)
        self.assertEqual(self.api.mem_get_info(device)[0], 30)
        self.api.set_memory_limit(before["allocated"] + 60, device)
        x.resize_(10)
        self.same_data(alias, torch.arange(2., 5.), index=1)
        self.assertEqual(self.api.max_memory_allocated(1), before["allocated"] + 60)
        self.api.reset_peak_memory_stats(1)
        self.assertEqual(self.api.max_memory_reserved(1), before["allocated"] + 40)
        x.untyped_storage().resize_(20)
        self.same_data(alias, torch.arange(2., 5.), index=1)
        with self.assertRaisesRegex(RuntimeError, "no longer fits"):
            x.cpu()
        self.assertEqual(self.api.current_device(), 0)

    def test_restride_without_shape_change(self):
        before = self.api.memory_stats()
        self.addCleanup(self.api.set_memory_limit, before["limit"])
        x = torch.empty_strided((2, 3), (0, 1), device="aigpu", dtype=torch.float32)
        x.fill_(3.)
        x.resize_(x.shape)
        self.assertEqual(x.stride(), (0, 1))
        self.api.set_memory_limit(before["allocated"] + 35)
        with self.assertRaises(torch.OutOfMemoryError):
            x.resize_(x.shape, memory_format=torch.contiguous_format)
        self.assertEqual(x.stride(), (0, 1))
        self.assertEqual(x.untyped_storage().nbytes(), 12)
        self.same_data(x, torch.full((2, 3), 3.))
        self.api.set_memory_limit(before["allocated"] + 36)
        x.resize_(x.shape, memory_format=torch.contiguous_format)
        self.assertEqual(x.stride(), (3, 1))
        self.assertEqual(x.untyped_storage().nbytes(), 24)
        x.fill_(1.)
        self.same_data(x, torch.ones((2, 3)))

    def test_serialization_preserves_sharing(self):
        x = torch.arange(20).reshape(4, 5)
        obj = x.to("aigpu:1")
        file = io.BytesIO()
        torch.save((obj, obj[:, 1::2]), file)
        for location in (None, "cpu", "aigpu:0"):
            file.seek(0)
            a, b = torch.load(file, map_location=location, weights_only=True)
            self.assertTrue(torch.equal(a.cpu(), x))
            self.assertEqual(b.device, torch.device(location or "aigpu:1"))
            self.assertEqual(a.untyped_storage().data_ptr(), b.untyped_storage().data_ptr())
            self.assertEqual(b.storage_offset(), 1)
            self.assertEqual(b.stride(), (5, 2))
            b.fill_(-7)
            self.assertEqual(a[0, 1].item(), -7)
