# SPDX-License-Identifier: Apache-2.0
"""Exercise collection on an already built PERF_ENABLE SimX regression."""

import argparse
import errno
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil

from tools.aigpu_prof.archive import verify
from tools.aigpu_prof.collector import Build, Request, collect
from tools.aigpu_prof.records import ProfileError, check, json_bytes, publish, read_json
from tools.aigpu_prof.report import html_report


@contextmanager
def altered(root):
    with TemporaryDirectory() as child:
        copy = Path(child) / "collection"
        shutil.copytree(root, copy)
        yield copy
        try:
            verify(copy)
        except ProfileError:
            return
        except OSError as error:
            if error.errno == errno.ELOOP:
                return
            raise
        raise AssertionError("altered replay was accepted")


def check_mutations(root):
    with altered(root) as copy:
        (copy / "class-1" / "work" / "kernel.vxbin").write_bytes(b"other program")
    with altered(root) as copy:
        stamp = copy / "program.stamp"
        stamp.write_bytes(stamp.read_bytes() + b"\n")
    with altered(root) as copy:
        log = copy / "class-7" / "runtime.log"
        log.write_bytes(log.read_bytes() + b"unaccounted line\n")
    with altered(root) as copy:
        log = copy / "class-1" / "runtime.log"
        target = copy / "other.log"
        log.rename(target)
        log.symlink_to(target)
    with altered(root) as copy:
        manifest = copy / "collection.json"
        data = read_json(manifest)
        data["runs"][0]["elapsed_ns"] = True
        manifest.write_bytes(json_bytes(data))
    with altered(root) as copy:
        manifest = copy / "collection.json"
        data = read_json(manifest)
        data["arguments"] = ["-n8"]
        manifest.write_bytes(json_bytes(data))
    with altered(root) as copy:
        (copy / "failure.json").write_bytes(b"{}")
    with altered(root) as copy:
        (copy / "profile.json").write_bytes(b"{}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    build = Build(args.build.resolve(strict=True), "demo")
    request = Request(build, args.out, (0, 1, 3, 4, 5, 6, 7, 11, 16), ("-n16",))
    profile = collect(request)
    check(profile == verify(args.out), "offline replay disagrees")
    check(profile.index()["cycles"].value > 0, "no measured cycles")
    check(profile.index()["instructions"].value > 0, "no instructions retired")
    for mode in request.modes:
        data = (args.out / f"class-{mode}" / "runtime.log").read_text()
        check("PASSED!" in data.splitlines(), "missing demo result")
    publish(args.out / "profile.html", html_report(profile))
    check_mutations(args.out)
    print(f"Verified {len(profile.measures)} measurements, nine native demo runs and eight rejection controls")


if __name__ == "__main__":
    main()
