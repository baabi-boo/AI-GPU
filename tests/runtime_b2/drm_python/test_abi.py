# SPDX-License-Identifier: Apache-2.0
"""Compile assertions against all native records before testing the shared library."""

import ctypes as ct
import os
from pathlib import Path
import re
import subprocess
import unittest

import aigpu_drm as drm
from aigpu_drm import _abi as abi


ROOT = Path(__file__).resolve().parents[3]
RUNTIME = ROOT / "sw/runtime_b2/include"
DRIVER = ROOT / "sw/driver/aigpu_drm/include"


def native_types():
    # Most names match directly. Group the exceptions by defining C header family.
    names = {
        "Snapshot": "struct ag_snapshot",
        "Placement": "struct ag_placement",
        "Events": "struct ag_event_batch",
        "Mappings": "struct ag_vm_snapshot",
        "Progress": "struct ag_progress",
        "Eviction": "struct ag_tier_progress",
        "BufferObject": "struct drm_aigpu_bo",
        "Mapping": "struct drm_aigpu_binding",
        "PageState": "struct drm_aigpu_page",
        "CacheStats": "aigpuDrmCacheStatistics",
    }
    for tag in (
        "Header Resources Link Query SliceSpec Reservation Slice Context Event Memory Fault Advice "
        "ServicePolicy Cache Pressure Range Victim Trim Headroom Demand Service Inspect "
        "Limits Sample Quarantine Observation Health"
    ).split():
        names[tag] = "struct drm_aigpu_" + re.sub(r"(?<!^)([A-Z])", r"_\1", tag).lower()
    for tag in (
        "Failure Cleanup Statistics Window View HistoryInfo ServiceRecord Page Reclaim PageTotals PageChanges "
        "Instruction Budget Cost ReportInfo Lane PacketLimits MoveCost Packet BatchInfo Binding ImageLimits "
        "RestoreOptions ImageInfo ImageView ImageObject ImagePage DeltaInfo Retention Revision LogInfo"
    ).split():
        names[tag] = "aigpuDrm" + tag
    for tag in (
        "ContextOptions Completion Profile GraphOptions GraphStats Patch PoolStats QueueStats BufferInfo StreamInfo"
    ).split():
        names[tag] = "aigpu" + tag
    return names


class Layout(unittest.TestCase):
    def test_native_layout(self):
        native = native_types()
        records = {k: v for k, v in vars(abi).items() if isinstance(v, type) and issubclass(v, ct.Structure)}
        self.assertEqual(set(native), set(records))
        lines = ["#include <aigpu/drm_image.h>"]
        for name, record in records.items():
            tag = native[name]
            checks = {"sizeof(" + tag + ")": ct.sizeof(record), "_Alignof(" + tag + ")": ct.alignment(record)}
            for field, kind in record._fields_:
                checks[f"offsetof({tag}, {field})"] = getattr(record, field).offset
                checks[f"sizeof((({tag}*)0)->{field})"] = ct.sizeof(kind)
            for expression, expected in checks.items():
                lines.append(f'_Static_assert({expression} == {expected}, "{expression}");')
        result = subprocess.run(
            [os.environ.get("CC", "cc"), "-std=c17", "-Werror", "-Wall", "-Wpedantic",
             f"-I{RUNTIME}", f"-I{DRIVER}", "-x", "c", "-fsyntax-only", "-"],
            input="\n".join(lines) + "\n", capture_output=True, text=True, timeout=45,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_load(self):
        runtime = drm.Runtime(os.environ["AIGPU_DRM_LIB"])
        self.assertEqual(runtime.path, Path(os.environ["AIGPU_DRM_LIB"]).resolve())
        self.assertEqual(set(drm.__all__), {key for key in drm.__all__ if hasattr(drm, key)})
        self.assertEqual(len(set(drm.__all__)), len(drm.__all__))
        with self.assertRaises(OSError):
            drm.Runtime(runtime.path / "nowhere" / "libaigpu_drm.so")
