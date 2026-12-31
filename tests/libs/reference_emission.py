# SPDX-License-Identifier: Apache-2.0
"""Typed C ABI adapter for speech operators over finite class emissions."""

import ctypes as c
import math

from reference_sequence import F32, Handle, Protocol, U32, case, library, ok


class Indexed(Protocol):
    """Validate staging for mixed labels and real-valued scores on either target."""

    def __init__(self, path, prefix, shape, sizes, names, integer_names, image=None):
        class Buffers(c.Structure):
            _fields_ = [(key, Handle) for key in names]

        self.lib = library(path)
        self.image = image
        self.handle = Handle()
        self.buffers = Buffers
        self.counts = sizes
        self.integers = frozenset(integer_names)
        case.assertTrue(self.integers.issubset(names))
        self.requirements = getattr(self.lib, prefix + "_requirements")
        self.host = getattr(self.lib, prefix + "_host")
        self.device = getattr(self.lib, prefix + "_run")
        self.requirements.argtypes = [c.POINTER(shape), c.POINTER(sizes)]
        jobs = [c.POINTER(shape), c.POINTER(Buffers)]
        self.host.argtypes = [*jobs, U32]
        self.device.argtypes = [Handle, *jobs]
        for fn in (self.requirements, self.host, self.device):
            fn.restype = c.c_int32

    def plan(self, shape):
        info = self.counts()
        ok(self.lib, self.requirements(shape, info))
        return info

    def evaluate(self, shape, inputs, outputs, workers=7, *, reject=False):
        info = self.plan(shape)
        case.assertEqual(info.staging_bytes, 4 * sum(outputs.values()))
        case.assertEqual(info.device_bytes, info.staging_bytes + info.workspace_bytes
                         + 4 * sum(map(len, inputs.values())))
        arrays = self.buffers()
        owners = {}

        def assign(key, values):
            case.assertTrue(hasattr(arrays, key))
            case.assertNotIn(key, owners)
            kind = U32 if key in self.integers else F32
            if len(values):
                owners[key] = (kind * len(values))(*values)
                setattr(arrays, key, c.addressof(owners[key]))

        for key, values in inputs.items():
            assign(key, values)
        for key, n in outputs.items():
            assign(key, [98765] * n)
        if self.handle:
            rc = self.device(self.handle, shape, arrays)
        else:
            rc = self.host(shape, arrays, workers)
        result = {key: list(owners.get(key, ())) for key in outputs}
        if reject:
            case.assertNotEqual(rc, 0)
            case.assertTrue(self.lib.aigpu_flash_error())
            for key, values in result.items():
                case.assertEqual(values, [98765] * len(values), key)
        else:
            ok(self.lib, rc)
        return result


def transform(scores, bias, scale, cap):
    affine = [float(x)*scale + b for x, b in zip(scores, bias, strict=True)]
    if cap:
        z = [math.tanh(x/cap) for x in affine]
        slopes = [1 - v*v for v in z]
        values = [v*cap for v in z]
    else:
        values, slopes = affine, [1.]*len(scores)
    peak = max(values)
    log_mass = math.log(math.fsum(math.exp(x-peak) for x in values))
    return [x - peak - log_mass for x in values], slopes


def collapse(path, blank):
    """Map a raw class path to labels and the half-open runs they occupy."""
    transcript = []
    times = []
    for t, symbol in enumerate(path):
        if symbol != blank:
            if not t or path[t-1] != symbol:
                transcript.append(symbol)
                times.append((t, t+1))
            else:
                times[-1] = times[-1][0], t+1
    return transcript, times
