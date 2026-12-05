# SPDX-License-Identifier: Apache-2.0
"""Bind the nine VC immediate covers to exact SAT sampling frames.

A durable key is an authored predicate, not a generated Yosys identifier, line
number or query index. This intentionally accepts only the immediate-cover
syntax and single flattened Slang source-origin form used by this harness.
Anything missing, changed or ambiguous is a configuration error, not a witness.
"""
from __future__ import annotations

from bisect import bisect_right
import re
from typing import NamedTuple

TOP = "VX_noc_formal_vc_credit"
SOURCE = "hw/dv/noc_coherence/formal/formal_noc_vc_credit.sv"


class Site(NamedTuple):
    label: str
    predicate: str
    frame: int


# The clean counter starts at four. After reset, four sends and the registered
# cover observation need frame 8. Do not extend the assertion bound or any
# other cover to compensate. Frames are exact endpoints, not a common bound.
SITES = (
    Site("credit_empty_p0_vc0", "cred_empty[0][0]", 8),
    Site("credit_full_after_tx_p0_vc0", "cred_full[0][0] && (cred_tx_used[0] > 32'd0)", 6),
    Site("sim_send_return_mid_credit_p0_vc0",
         "prev_sim_send_ret_q[0][0] && (cred_avail[0][0] > '0) && (cred_avail[0][0] < CREDIT_W'(VC_DEPTH))", 6),
    Site("raw_credit_underflow_p0_vc0", "raw_uf_fault[0][0]", 6),
    Site("raw_credit_overflow_p0_vc0", "raw_of_fault[0][0]", 6),
    Site("age_escalation_grant", "age_grant_valid && age_grant_esc && (age_esc_tot >= 32'd1)", 6),
    Site("age_last_requester_granted", "age_grant_valid && (age_grant_idx == AGE_IDX_W'(AGE_REQS - 1))", 6),
    Site("dual_output_valid_p0_p1_grant_p0_vc0",
         "xbar_out_valid[0] && xbar_out_valid[1] && sw_grant_vc[0][0]", 6),
    Site("output4_valid_with_swa_conflict_recorded", "xbar_out_valid[4] && (swa_conflicts > 32'd0)", 6),
)

Span = tuple[int, int, int, int]


class BoundSite(NamedTuple):
    site: Site
    span: Span


# Tokenize rather than deleting whitespace: splitting &&, identifiers, or
# sized constants must not turn an edited predicate into the original one.
_LEX = re.compile(r"""(?x)
      (?P<skip> \s+ | //[^\n]* | /\* [\s\S]*? \*/ )
    | "(?:\\.|[^"\\\n])*" | (?P<bad>/\*|")
    | \\[^\s]+
    | (?:[0-9][0-9_]*)?'[sS]?[bBoOdDhH][0-9a-fA-FxXzZ?_]+ | '[01xXzZ]
    | [a-zA-Z_$][a-zA-Z0-9_$]* | [0-9][0-9_]*
    | ===|!==|==\?|!=\?|&&|\|\||>=|<=|==|!=|<<|>>|\+\+|--|::|\+:|-:
    | [\s\S]""")


def _tokens(text: str) -> list[re.Match[str]]:
    result = []
    for token in _LEX.finditer(text):
        if token.lastgroup == "bad":
            raise ValueError("unterminated SystemVerilog comment or string")
        if token.lastgroup != "skip":
            result.append(token)
    return result


def _authored_spans(source: str) -> dict[Span, Site]:
    by_pred = {tuple(t[0] for t in _tokens(s.predicate)): s for s in SITES}
    if (len(SITES) != 9 or len(by_pred) != 9 or len({s.label for s in SITES}) != 9
            or any(type(s.frame) is not int or s.frame < 1 for s in SITES)):
        raise ValueError("invalid VC cover policy")
    tokens = _tokens(source)
    words = [t[0] for t in tokens]
    if words.count("module") != 1 or words.count("endmodule") != 1:
        raise ValueError("unexpected authored VC module")
    start, end = words.index("module"), words.index("endmodule")
    if not start + 1 < end or words[start + 1] != TOP:
        raise ValueError("unexpected authored VC top")
    starts = [0, *(m.end() for m in re.finditer("\n", source))]

    def point(offset: int) -> tuple[int, int]:
        line = bisect_right(starts, offset) - 1
        # Use 1-based, half-open UTF-8 byte columns for the native source join.
        return line + 1, len(source[starts[line]:offset].encode("utf-8")) + 1

    sites: dict[Span, Site] = {}
    seen: set[str] = set()
    for i, word in enumerate(words):
        if word != "cover":
            continue
        if not start < i < end or words[i+1:i+2] != ["("]:
            raise ValueError("unsupported VC cover form or scope")
        depth, j = 1, i + 2
        while depth and j < end:
            depth += (words[j] == "(") - (words[j] == ")")
            j += 1
        if depth or j >= end or words[j] != ";":
            raise ValueError("unclosed or unsupported authored VC cover")
        site = by_pred.get(tuple(words[i+2:j-1]))
        if site is None or site.label in seen:
            raise ValueError(f"unknown or duplicate authored VC cover at {point(tokens[i].start())}")
        sites[(*point(tokens[i].start()), *point(tokens[j].end()))] = site
        seen.add(site.label)
    if len(sites) != len(SITES):
        raise ValueError(f"missing authored VC cover(s): expected {len(SITES)}, found {len(sites)}")
    return sites


_SRC = re.compile(r'attribute\s+\\src\s+"' + re.escape(SOURCE)
                  + r':([1-9]\d*)\.([1-9]\d*)-([1-9]\d*)\.([1-9]\d*)"')
# The exact native scalar IDs are later embedded in a Yosys command. Accept
# the simple ID spelling produced by this frontend, never a sigspec/constant.
_ID = re.compile(r"[\\$][A-Za-z0-9_$.:+-]+")


def map_sites(source: str, rtlil: str, cells: list[tuple[str, str, str]]) -> dict[str, BoundSite]:
    """Map *every* original parsed (cell, A, EN) to its full source span."""
    authored = _authored_spans(source)
    if len(cells) != len(SITES) or len({name for name, _, _ in cells}) != len(cells):
        raise ValueError(f"expected exactly {len(SITES)} unique VC cover cells, found {len(cells)}")
    native = {name: (a, en) for name, a, en in cells}
    wanted = {pin for pins in native.values() for pin in pins}
    if (any(not _ID.fullmatch(ident) for ident in {*native, *wanted})
            or any(a == en for a, en in native.values()) or len(set(native.values())) != len(cells)):
        raise ValueError("invalid or aliased VC cover cell or pins")

    lines = rtlil.splitlines()
    module_lines = [i for i, line in enumerate(lines) if line.lstrip().split(maxsplit=1)[:1] == ["module"]]
    module_ends = [i for i, line in enumerate(lines) if line.rstrip() == "end"]
    if (len(module_lines) != 1 or len(module_ends) != 1 or module_lines[0] >= module_ends[0]
            or lines[module_lines[0]].split() != ["module", "\\" + TOP]):
        raise ValueError("unexpected RTLIL hierarchy for VC cover inventory")
    found: dict[str, BoundSite] = {}
    scalars: set[str] = set()
    origins: list[str] = []
    for line in lines[module_lines[0]+1:module_ends[0]]:
        fields = line.split()
        if fields[:1] == ["attribute"]:
            if fields[1:2] == ["\\src"]:
                origins.append(line.strip())
            continue
        if fields[:1] == ["wire"] and fields[-1] in wanted:
            name = fields[-1]
            if (name in scalars or fields.count("width") > 1
                    or ("width" in fields and fields[fields.index("width") + 1:][:1] != ["1"])):
                raise ValueError(f"duplicate or non-scalar VC cover pin {name}")
            scalars.add(name)
        elif fields[:2] == ["cell", "$cover"]:
            if len(fields) != 3 or fields[2] not in native or fields[2] in found:
                raise ValueError("unexpected or duplicate native VC cover cell")
            origin = _SRC.fullmatch(origins[0]) if len(origins) == 1 else None
            if origin is None:
                raise ValueError(f"missing, ambiguous or foreign VC origin for {fields[2]}")
            span = tuple(map(int, origin.groups()))
            site = authored.pop(span, None)
            if site is None:
                raise ValueError(f"unknown or duplicate VC source span {span}")
            found[fields[2]] = BoundSite(site, span)
        origins.clear()
    if authored or found.keys() != native.keys() or scalars != wanted:
        raise ValueError("incomplete VC source, native cover cell or scalar pin inventory")
    return found
