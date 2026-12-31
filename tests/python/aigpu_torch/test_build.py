# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import torch
from aigpu_torch.build import BuildError, Builder, Toolchain
from aigpu_torch.registration import _available, _check_receipt


class Build(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home = Path(folder.name)
        self.builder = Builder(home / "output with spaces")
        self.source = home / "input with spaces"
        self.source.mkdir()
        self.builder.source = self.source
        self.header = self.source / "a.hpp"
        self.header.write_text("constexpr int kValue = 1;\n")
        self.a = self.source / "a.cpp"
        self.a.write_text('#include "a.hpp"\nint first() {return kValue;}\n')
        (self.source / "b.cpp").write_text("int second() {return 2;}\n")

    def test_incremental_compile(self):
        first = self.builder.build()
        self.assertEqual(first["reused"], [])
        self.assertTrue(first["relinked"])
        _check_receipt(torch, self.builder.plugin)
        second = self.builder.build()
        self.assertEqual(second["reused"], ["a.cpp", "b.cpp"])
        self.assertFalse(second["relinked"])
        self.header.write_text("constexpr int kValue = 17;\n")
        third = self.builder.build()
        self.assertEqual(third["reused"], ["b.cpp"])
        self.assertNotEqual(third["sha256"], second["sha256"])
        (self.builder.objects / "b.o").write_bytes(b"broken")
        fourth = self.builder.build()
        self.assertEqual(fourth["reused"], ["a.cpp"])
        self.assertTrue(fourth["relinked"])
        self.builder.plugin.write_bytes(b"broken")
        with self.assertRaisesRegex(RuntimeError, "bytes"):
            _check_receipt(torch, self.builder.plugin)
        fifth = self.builder.build()
        self.assertEqual(fifth["reused"], ["a.cpp", "b.cpp"])
        self.assertTrue(fifth["relinked"])
        _check_receipt(torch, self.builder.plugin)

    def test_header_mutation_during_compile(self):
        run = self.builder._execute
        def interfering(argv):
            run(argv)
            if "-c" in argv and self.a in argv:
                self.header.write_text("constexpr int kValue = 2;\n")
        with patch.object(self.builder, "_execute", interfering):
            with self.assertRaisesRegex(BuildError, "dependencies changed"):
                self.builder.build()
        self.assertFalse(self.builder.plugin.exists())
        self.assertFalse((self.builder.objects / "a.o").exists())

    def test_invalid_build(self):
        with self.assertRaises(BuildError):
            Builder(Path(__file__).resolve().parent)
        with self.assertRaises(BuildError):
            Toolchain.detect("invalid-toolchain-name-2429")
        with self.assertRaises(BuildError):
            Builder(self.builder.output, mode="fast")
        if hasattr(torch, "aigpu"):
            with self.assertRaisesRegex(RuntimeError, "already named"):
                _available(torch)

    def test_incompatible_build(self):
        self.builder.output.mkdir()
        self.builder.receipt.write_text("[]")
        with self.assertRaisesRegex(RuntimeError, "invalid"):
            _check_receipt(torch, self.builder.plugin)
        info = self.builder.tools.identity()
        info["torch"] = "0.0"
        self.builder.receipt.write_text(json.dumps({"recipe": {"tools": info}}))
        with self.assertRaisesRegex(RuntimeError, "incompatible"):
            _check_receipt(torch, self.builder.plugin)
