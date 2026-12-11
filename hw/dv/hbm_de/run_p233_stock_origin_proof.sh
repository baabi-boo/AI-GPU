#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
if (($# != 4)); then
    printf 'usage: %s VERILATOR IVERILOG VVP BUILD_DIRECTORY\n' "$0" >&2
    exit 2
fi
v=$(realpath "$(command -v "$1")")
i=$(realpath "$(command -v "$2")")
vp=$(realpath "$(command -v "$3")")
build=$(realpath "$4")
dv=$(cd -- "$(dirname -- "$0")" && pwd -P)
src=$(cd -- "$dv/../../.." && pwd -P)
rtl="$src/hw/rtl"
cfg="$build/hw"
test -s "$cfg/VX_config.vh" -a -s "$cfg/VX_types.vh"
mkdir -p "$build/wave16-tmem-stock-write-origin"
out=$(mktemp -d "$build/wave16-tmem-stock-write-origin/run.XXXXXX")
"$v" --version >"$out/verilator.log"
grep -Fq 'Verilator 5.050 ' "$out/verilator.log"
python3 -I -S -B - "$src" >"$out/ordered-rtl.list" <<'PY'
import json,sys
from hashlib import file_digest
from pathlib import Path
root=Path(sys.argv[1])
roles=json.loads((root/"sim/common/dxa_cold_kpair/product-rtl.json").read_text())
assert len(roles)==len({name for name,digest in roles})==117
for name,digest in roles:
    p=root/name
    assert p.resolve(strict=True)==p and p.is_relative_to(root)
    with p.open("rb") as f:
        assert file_digest(f,"sha256").hexdigest()==digest,name
    print(p)
PY
mapfile -t inputs <"$out/ordered-rtl.list"
"$i" -g2012 -s tb_tmem_write_arbiter_origin -o "$out/unit.vvp" \
 "$rtl/tmem/ctrl/VX_tmem_write_arbiter_origin.sv" "$dv/tb_tmem_write_arbiter_origin.sv" >"$out/unit-build.log" 2>&1
"$vp" "$out/unit.vvp" >"$out/unit.log" 2>&1
grep -Fx 'P233_WRITE_ORIGIN_UNIT_PASS checks=8' "$out/unit.log"
python3 -I -S -B "$dv/derive_p233_stock_tmem_fixture.py" \
 --source "$rtl/dxa/v2/VX_dxa_v2_guarded_gzip_tmem_top.sv" --output "$out/p233_stock_tmem_fixture.sv"
top=tb_tmem_tagged_stock_commit
OBJCACHE= "$v" --timing --binary -j 1 --assert -Wall -DASSERTIONS -DSIMULATION \
 -DVX_CFG_XLEN=64 -DVX_CFG_XLEN_64 -I"$cfg" -I"$rtl" -I"$rtl/libs" -I"$rtl/tmem" -I"$rtl/tcu/v2" \
 "$src/hw/unittest/verilator.vlt.in" --top-module "$top" --Mdir "$out/obj" "${inputs[@]}" \
 "$out/p233_stock_tmem_fixture.sv" "$dv/$top.sv" >"$out/native-build.log" 2>&1
"$out/obj/V$top" >"$out/native.log" 2>&1
grep -E '^P233_STOCK_TAGGED_COMMIT_PASS checks=[0-9]+ stocks=2 bank_writes=16$' "$out/native.log"
python3 -I -S -B - "$out" "$src" "$top" <<'PY'
import shlex,sys
from pathlib import Path
from hashlib import file_digest
out,src=map(Path,sys.argv[1:3])
top=sys.argv[3]
cas=(out/"obj"/("V"+top+"__verFiles.dat"))
opens={}
for row in cas.read_text().splitlines():
    if row.startswith("S "):
        v=shlex.split(row); p=Path(v[-1])
        assert p.is_file() and p.resolve(strict=True)==p and p.stat().st_size==int(v[1])
        assert p not in opens,p
        with p.open("rb") as f:
            opens[p]=file_digest(f,"sha256").hexdigest()
expected={Path(k) for k in (out/"ordered-rtl.list").read_text().splitlines()}
expected.add(src/"hw/dv/hbm_de"/(top+".sv"))
assert expected <= set(opens)
assert {p for p in opens if p.suffix==".sv" and p.is_relative_to(src/"hw")}==expected
assert out/"p233_stock_tmem_fixture.sv" in opens
(out/"actual-source-opens.sha256").write_text("".join(f"{h}  {p}\n" for p,h in opens.items()))
PY
(
 cd "$out"
 sha256sum "obj/V$top" obj/*__verFiles.dat native.log native-build.log unit.log unit.vvp \
   ordered-rtl.list actual-source-opens.sha256 p233_stock_tmem_fixture.sv >evidence.sha256
 sha256sum --status -c evidence.sha256
)
printf 'P233 stock write origin evidence: %s\n' "$out"
