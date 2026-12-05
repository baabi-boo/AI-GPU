# SPDX-License-Identifier: Apache-2.0
"""Bind all thirteen original MOESI covers to their sampled native pins.

This verifies source-to-native inventory on the stock flattened lowering, not
source/netlist equivalence or SAT reachability. Query frames are runner policy.
"""
from __future__ import annotations

from bisect import bisect_right
import re
from typing import NamedTuple

TOP = "VX_l2_formal_moesi_invariants"
SOURCE = "hw/dv/noc_coherence/formal/formal_moesi_invariants.sv"

Span = tuple[int, int, int, int]


class Site(NamedTuple):
    label: str
    predicate: str
    original_span: Span


# Original review anchors, using 1-based, half-open UTF-8 byte columns.
# A reformatted source must match the same predicate tokens and its *current*
# span in native RTLIL; the anchors are not generated cell IDs or query indices.
SITES = (
    Site("dir_update_invalid", "dir_upd_valid && (dir_upd_entry.state == DIR_ST_I)", (792, 13, 792, 72)),
    Site("dir_update_shared_at_least_two", "dir_upd_valid && (dir_upd_entry.state == DIR_ST_S) && "
         "(ref_popcnt16(dir_upd_entry.sharer_vec) >= 5'd2)", (793, 13, 793, 124)),
    Site("dir_update_exclusive_one", "dir_upd_valid && (dir_upd_entry.state == DIR_ST_E) && "
         "(ref_popcnt16(dir_upd_entry.sharer_vec) == 5'd1)", (794, 13, 794, 124)),
    Site("dir_update_owned_at_least_two", "dir_upd_valid && (dir_upd_entry.state == DIR_ST_O) && "
         "(ref_popcnt16(dir_upd_entry.sharer_vec) >= 5'd2)", (795, 13, 795, 124)),
    Site("dir_update_modified_one", "dir_upd_valid && (dir_upd_entry.state == DIR_ST_M) && "
         "(ref_popcnt16(dir_upd_entry.sharer_vec) == 5'd1)", (796, 13, 796, 124)),
    Site("dir_update_owned_after_mo_a", "dir_upd_valid && (fsm_prev_dir_st_q == DIR_ST_MO_A) && "
         "(dir_upd_entry.state == DIR_ST_O)", (797, 13, 797, 110)),
    Site("dir_update_sm_a", "dir_upd_valid && (dir_upd_entry.state == DIR_ST_SM_A)", (798, 13, 798, 75)),
    Site("snoop_make_inv", "snp_cmd_valid && (snp_cmd_op == COH_SNP_MAKE_INV)", (799, 13, 799, 71)),
    Site("coh_response_ack", "coh_rsp_out.valid && (coh_rsp_out.rsp_op == COH_RSP_ACK)", (800, 13, 800, 78)),
    Site("writeback_synthetic_ack_with_data", "prev_wb_race_hit_q && synth_ack_valid && "
         "(race_wb_data_buf != '0)", (801, 13, 801, 87)),
    Site("upgrade_loser_nack", "prev_upg_race_hit_q && race_upgrade_loser_nack && "
         "(race_rsp_out.rsp_op == COH_RSP_NACK)", (802, 13, 802, 109)),
    Site("raw_proto_alert_code_one", "raw_proto_alert && (raw_proto_code == 8'h01)", (803, 13, 803, 66)),
    Site("dir_update_new_poison", "dir_upd_valid && (dir_upd_entry.state == DIR_ST_POISON) && "
         "(last_committed_st_q != DIR_ST_POISON)", (804, 13, 804, 119)),
)


class BoundSite(NamedTuple):
    site: Site
    span: Span
    predicate_span: Span
    A: str
    EN: str


# Do not merge split names/operators/literals by stripping whitespace.
_LEX = re.compile(r"""(?x)
      (?P<skip> \s+ | //[^\n]* | /\* [\s\S]*? \*/ )
    | "(?:\\.|[^"\\\n])*" | (?P<bad>/\*|")
    | \\[^\s]+
    | (?:[0-9][0-9_]*)?'[sS]?[bBoOdDhH][0-9a-fA-FxXzZ?_]+ | '[01xXzZ]
    | [a-zA-Z_$][a-zA-Z0-9_$]* | [0-9][0-9_]*
    | ===|!==|==\?|!=\?|&&|\|\||>=|<=|==|!=|<<|>>|\+\+|--|::|\+:|-:
    | [\s\S]""")
_GUARD = "always @(posedge clk) begin f_cyc_q <= f_cyc_q + 8'd1; if (!reset && (f_cyc_q >= 8'd2)) begin"
_ID = re.compile(r"[\\$][A-Za-z0-9_$.:+-]+")
_ORIGIN = re.compile(r'"' + re.escape(SOURCE) + r':([1-9]\d*)\.([1-9]\d*)-([1-9]\d*)\.([1-9]\d*)"')
_CELL = re.compile(r"(?m)^((?:  attribute [^\n]+\n)*)  cell (\S+) (\S+)\n((?:    [^\n]*\n)*)  end$")
_WIRE = re.compile(r"(?m)^((?:  attribute [^\n]+\n)*)  wire ([^\n]+)$")


def _tokens(text: str) -> list[re.Match[str]]:
    tokens = list(_LEX.finditer(text))
    if any(x.lastgroup == "bad" for x in tokens):
        raise ValueError("unterminated SystemVerilog comment or string")
    return [x for x in tokens if x.lastgroup != "skip"]


def _authored(source: str) -> tuple[dict[Span, tuple[Site, Span]], Span]:
    tokens = _tokens(source)
    words = [x[0] for x in tokens]
    if words.count("module") != 1 or words.count("endmodule") != 1:
        raise ValueError("expected one authored MOESI module")
    start, end = words.index("module"), words.index("endmodule")
    guard = [x[0] for x in _tokens(_GUARD)]
    guards = [i for i in range(start + 2, end) if words[i:i+len(guard)] == guard]
    if words[start+1:start+2] != [TOP] or len(guards) != 1:
        raise ValueError("unexpected authored MOESI top or sample guard")

    offsets = [0, *(m.end() for m in re.finditer("\n", source))]

    def point(offset: int) -> tuple[int, int]:
        line = bisect_right(offsets, offset) - 1
        return line + 1, len(source[offsets[line]:offset].encode("utf-8")) + 1

    def span(first: int, last: int) -> Span:
        return (*point(tokens[first].start()), *point(tokens[last].end()))

    opening = guards[0] + len(guard) - 1
    guard_span = span(guards[0] + guard.index("if") + 2, opening - 2)
    # An immediate cover must be a direct statement under the stock guard.
    direct = set()
    depth = 1
    for i in range(opening + 1, end):
        depth += (words[i] == "begin") - (words[i] == "end")
        if not depth:
            break
        if depth == 1 and words[i] == "cover" and words[i-1] in {"begin", "end", ";"}:
            direct.add(i)
    if depth:
        raise ValueError("unterminated authored cover guard")

    policy = {tuple(x[0] for x in _tokens(s.predicate)): s for s in SITES}
    if len(policy) != 13 or len({s.label for s in SITES}) != 13:
        raise ValueError("invalid original MOESI cover policy")
    found = {}
    for i, word in enumerate(words):
        if word != "cover":
            continue
        if i not in direct or words[i+1:i+2] != ["("]:
            raise ValueError(f"unsupported authored MOESI cover at {point(tokens[i].start())}")
        level, j = 1, i + 2
        while level and j < end:
            level += (words[j] == "(") - (words[j] == ")")
            j += 1
        if level or j >= end or words[j] != ";":
            raise ValueError("unclosed or unsupported authored MOESI cover")
        site = policy.pop(tuple(words[i+2:j-1]), None)
        if site is None:
            raise ValueError(f"unknown or duplicate authored MOESI predicate at {point(tokens[i].start())}")
        found[span(i, j)] = (site, span(i + 2, j - 2))
    if policy or len(found) != 13:
        raise ValueError("missing original authored MOESI cover(s)")
    return found, guard_span


def _fields(text: str, key: str) -> dict[str, str]:
    pairs = re.findall(rf"(?m)^ +{key} \\(\w+) (.+)$", text)
    fields = dict(pairs)
    if len(pairs) != len(fields):
        raise ValueError(f"duplicate native {key}")
    return fields


def _origin(attrs: str) -> Span:
    origin = _ORIGIN.fullmatch(_fields(attrs, "attribute").get("src", ""))
    if origin is None:
        raise ValueError("missing, ambiguous or foreign MOESI source origin")
    return tuple(map(int, origin.groups()))


def map_sites(source: str, rtlil: str, cells: list[tuple[str, str, str]]) -> dict[str, BoundSite]:
    """Join the real covers to their own scalar A and original shared sampled EN."""
    authored, guard_span = _authored(source)
    native = {name: (a, en) for name, a, en in cells}
    inputs = {a for a, _ in native.values()}
    enables = {en for _, en in native.values()}
    wanted = inputs | enables
    if (len(cells) != 13 or len(native) != 13 or len(inputs) != 13 or len(enables) != 1
            or inputs & enables or native.keys() & wanted
            or any(not _ID.fullmatch(x) for x in [*native, *wanted])):
        raise ValueError("expected thirteen unique scalar MOESI cover A pins and one distinct EN")

    rtlil = rtlil.replace("\r\n", "\n")
    if (re.findall(r"(?m)^ *module .+$", rtlil) != ["module \\" + TOP]
            or len(re.findall(r"(?m)^end$", rtlil)) != 1 or not rtlil.rstrip().endswith("\nend")):
        raise ValueError("expected one complete flattened MOESI top")
    scalars = {}
    for match in _WIRE.finditer(rtlil):
        *mods, name = match[2].split()
        if name in wanted:
            if name in scalars or mods not in ([], ["width", "1"]):
                raise ValueError(f"duplicate or non-scalar sampled cover pin {name}")
            scalars[name] = _fields(match[1], "attribute")
    en, = enables
    if scalars.keys() != wanted or scalars[en].get("init") != "1'0":
        raise ValueError("missing scalar MOESI cover pin or original EN initialization")

    found, drivers, names = {}, {}, set()
    all_spans = set(authored)
    for match in _CELL.finditer(rtlil):
        attrs, kind, name, body = match.groups()
        if name in names:
            raise ValueError("duplicate native MOESI cell")
        names.add(name)
        pins = _fields(body, "connect")
        for pin in ("Q", "Y"):
            if pin in pins:
                drivers.setdefault(pins[pin], []).append((attrs, kind, body, pins))
        if kind != "$cover":
            continue
        span = _origin(attrs)
        site = authored.pop(span, None)
        if (name not in native or site is None or set(pins) != {"A", "EN"}
                or (pins["A"], pins["EN"]) != native[name]
                or _fields(attrs, "attribute").get("trg_on_gclk") != "1"):
            raise ValueError("unmatched, duplicate or changed native MOESI cover binding")
        found[name] = BoundSite(site[0], span, site[1], pins["A"], pins["EN"])
    if (authored or found.keys() != native.keys()
            or len(names) != len(re.findall(r"(?m)^  cell ", rtlil))):
        raise ValueError("incomplete native MOESI cover inventory")

    def driver(net: str, expected: str) -> tuple[str, dict[str, str], dict[str, str]]:
        records = drivers.get(net, [])
        if len(records) != 1 or records[0][1] != expected:
            raise ValueError(f"missing or ambiguous {expected} driver for {net}")
        attrs, _, body, pins = records[0]
        return attrs, _fields(body, "parameter"), pins

    def sample(net: str) -> tuple[Span, str]:
        attrs, params, pins = driver(net, "$dff")
        if (params != {"CLK_POLARITY": "1", "WIDTH": "1"} or set(pins) != {"CLK", "D", "Q"}
                or pins["CLK"] != r"\clk" or not _ID.fullmatch(pins["D"]) or pins["D"] in wanted):
            raise ValueError(f"unexpected MOESI sampler for {net}")
        return _origin(attrs), pins["D"]

    def logic_origin(net: str) -> Span:
        attrs, params, _ = driver(net, "$logic_and")
        if params.get("Y_WIDTH") != "1":
            raise ValueError(f"unexpected non-scalar predicate for {net}")
        return _origin(attrs)

    for site in found.values():
        origin, d = sample(site.A)
        if origin != site.span or logic_origin(d) != site.predicate_span:
            raise ValueError(f"sampled A does not belong to {site.site.label}")
    origin, d = sample(en)
    _, params, mux = driver(d, "$mux")
    if (origin not in all_spans or params != {"WIDTH": "1"} or set(mux) != {"A", "B", "S", "Y"}
            or mux["A"] != "1'0" or mux["B"] != "1'1" or logic_origin(mux["S"]) != guard_span):
        raise ValueError("shared MOESI EN does not sample the original cover guard")
    return found
