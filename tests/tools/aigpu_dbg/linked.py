# SPDX-License-Identifier: Apache-2.0
"""Check linked RISC-V line programs against LLVM, including zlib sections."""

from argparse import ArgumentParser
from pathlib import Path
from subprocess import check_call, check_output
from tempfile import TemporaryDirectory
import json
import sys

from tools.aigpu_dbg import DebugError, Image, Symbols
from tools.aigpu_dbg.binary import require
from tools.aigpu_dbg.symbols import SourceMap

SOURCE = """volatile unsigned output[8];

__attribute__((noinline))
unsigned mix(unsigned input) {
    unsigned result = 0;
    for (int i = 0; i < 8; ++i) {
        result += input + i;
        output[i] = result;
    }
    return result;
}

void _start(void) {
    output[0] = mix(17);
    for (;;) __asm__ volatile ("nop");
}
"""


def check(path, llvm):
    symbols = Symbols.open(path)
    image = symbols.image
    require(image.build_id and image.resolve("_start") == image.entry, "ELF identity mismatch")
    entry = image.resolve("mix")
    require(image.resolve("mix+0x2") == entry + 2, "offset mismatch")
    require(image.resolve("mix-2") == entry - 2, "negative offset mismatch")
    bss = image.resolve("output")
    require(image.read(bss, 32) == bytes(32), "BSS was not zero filled")
    require(len(symbols.lines.units) == 1, "expected one line program")
    rows = list(symbols.instructions(entry, count=256))
    argv = [llvm / "llvm-addr2line", "-e", path, *(hex(row["frame"]["address"]) for row in rows)]
    lines = check_output(argv, text=True).splitlines()
    require(len(rows) == len(lines) and len(rows) >= 10, "incomplete oracle")
    points = 0
    for row, line in zip(rows, lines, strict=True):
        name, number = line.rsplit(":", 1)
        frame = row["frame"]
        number, sep, discriminator = number.partition(" (discriminator ")
        require(int(number) == frame["line"], f"{path} {line} {row}")
        if sep:
            require(int(discriminator.removesuffix(")")) == frame["discriminator"],
                    "line discriminator mismatch")
        require(Path(name).name == Path(frame["source"]).name, "file mismatch")
        require(frame["address"] in range(entry, entry + 256), "unexpected program counter")
        points += 1
    site = symbols.frame(entry)
    require(site.address in symbols.breakpoints("sample.c:" + str(site.line)), "reverse lookup failed")
    source = SourceMap([(str(path.parent), path.parent), (".", path.parent)])
    excerpt = list(source.excerpt(site, context=1))
    require(any(s.current and s.text == SOURCE.splitlines()[site.line - 1] for s in excerpt),
            "source mapping mismatch")
    relocated = Symbols.open(path, bias=0x100000)
    require(relocated.frame(entry + 0x100000).line == site.line, "incorrect relocated address")
    for action, args in (("image", ["--functions"]), ("code", ["mix", "--limit", "2"]),
                         ("symbolize", ["_start", "mix", "mix+2"])):
        output = check_output([sys.executable, "-m", "tools.aigpu_dbg", action, path, *args])
        require(json.loads(output), "empty CLI response")
    return points


def main():
    parser = ArgumentParser()
    parser.add_argument("--gcc", required=True, type=Path)
    parser.add_argument("--llvm", required=True, type=Path)
    args = parser.parse_args()
    total = 0
    with TemporaryDirectory(dir=Path.cwd()) as temp:
        root = Path(temp)
        source = root / "sample.c"
        source.write_text(SOURCE)
        for bits in (32, 64):
            for version in (2, 3, 4, 5):
                output = root / f"rv{bits}-v{version}.elf"
                check_call([args.gcc, f"-march=rv{bits}imac", "-mabi=" + ("ilp32" if bits == 32 else "lp64"),
                            "-nostdlib", "-O1", f"-gdwarf-{version}", "-Wl,--build-id",
                            "-Wl,-Ttext=0x10000", source, "-o", output])
                total += check(output, args.llvm)
        compressed = root / "compressed.elf"
        check_call([args.llvm / "llvm-objcopy", "--compress-debug-sections=zlib", output, compressed])
        total += check(compressed, args.llvm)
        damaged = bytearray(compressed.read_bytes())
        image = Image(damaged)
        section = image.section(".debug_line")
        require(section.flags & 0x800, "expected a compressed debug section")
        damaged[section.offset + section.size - 1] ^= 1
        try:
            Symbols(Image(damaged)).lines
        except DebugError:
            pass
        else:
            raise AssertionError("damaged zlib stream was accepted")
    print(f"Validated {total} PCs in nine ELF images against llvm-addr2line")


if __name__ == "__main__":
    main()
