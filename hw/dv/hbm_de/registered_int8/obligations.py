# SPDX-License-Identifier: Apache-2.0
"""Counterexample queries for the registered eight-lane signed INT8 dot accumulator."""

TOP = "VX_tcu_v2_int8_dot_acc"
OUTPUTS = dict(valid_out=1, lane_prod_s16_out=128, exact_sum_s36_out=36, d_int32_out=32,
               overflow_out=1, sat_pos_out=1, sat_neg_out=1, zero_sum_out=1, abs_sum_u32_out=32)


def pin(name, index=0):
    return f"(|{TOP}_n {name}| x{index})"


def edge(i):
    return f"(|{TOP}_t| x{i} x{i+1})"


def bv(value, width=36):
    return f"(_ bv{value % (1 << width)} {width})"


def part(signal, index, width):
    return f"((_ extract {(index+1)*width-1} {index*width}) {signal})"


def extend(expr, bits):
    return f"((_ sign_extend {bits}) {expr})"


def op(name, *args):
    return f"({name} {' '.join(args)})"


def different(a, b):
    return op("distinct", a, b)


def same(a, b):
    return op("=", a, b)


def negate(x):
    return op("not", x)


def both(*xs):
    return op("and", *xs)


def select(test, yes, no):
    return op("ite", test, yes, no)


def add(*xs):
    return op("bvadd", *xs)


class Batch:
    """Independent checks under push/pop. State zero has no implicit reset or input constraint."""

    def __init__(self, edges=0):
        self.lines = ["(set-option :timeout 15000)"]
        for i in range(edges + 1):
            self.lines.append(f"(declare-const x{i} |{TOP}_s|)")

    def words(self, *names):
        self.lines.extend(f"(declare-const {name} (_ BitVec 36))" for name in names)

    def check(self, label, *constraints, bitblast=False, witness=None):
        self.lines.extend([f'(echo "{label}")', "(push)"])
        self.lines.extend(f"(assert {expr})" for expr in constraints)
        if witness:
            for name, (sort, expr) in witness.items():
                self.lines.append(f"(define-fun {name} () {sort} {expr})")
        self.lines.append("(check-sat-using (then simplify propagate-values solve-eqs bit-blast sat))"
                          if bitblast else "(check-sat)")
        if witness:
            self.lines.append(f"(get-value ({' '.join(witness)}))")
        self.lines.append("(pop)")

    def script(self, model):
        return "\n".join([model, *self.lines, "(exit)", ""]).encode()


def transition():
    q = Batch(6)
    reset, enable, valid = pin("reset"), pin("enable"), pin("valid_out")
    advance = both(negate(reset), enable)
    saturate = pin("int_saturate")
    sampled = dict(valid_out=pin("valid_in"), d_int32_out=pin("comb_d_int32"),
                   exact_sum_s36_out=pin("comb_exact_sum"), lane_prod_s16_out=pin("comb_lane_prod_u16"),
                   overflow_out=pin("comb_overflow"), zero_sum_out=pin("comb_zero_sum"),
                   sat_pos_out=both(saturate, pin("comb_gt_max")), sat_neg_out=both(saturate, pin("comb_lt_min")),
                   abs_sum_u32_out=pin("comb_abs_u32"))
    cleared = {name: "true" if name == "zero_sum_out" else "false" if width == 1 else bv(0, width)
               for name, width in OUTPUTS.items()}

    def matches(values):
        return both(*(same(pin(name, 1), values[name]) for name in OUTPUTS))

    q.check("reset", edge(0), reset, negate(matches(cleared)))
    q.check("hold", edge(0), negate(reset), negate(enable), negate(matches({name: pin(name) for name in OUTPUTS})))
    q.check("sample", edge(0), advance, negate(matches(sampled)))
    for bit in ("true", "false"):
        q.check("flush-" + bit, edge(0), reset, valid, same(enable, bit), pin("valid_in"), matches(cleared))
    q.check("changing-input", edge(0), negate(reset), negate(enable), valid, negate(pin("valid_in")),
            pin("valid_out", 1), different(pin("a_int8_in"), pin("a_int8_in", 1)),
            different(pin("b_int8_in"), pin("b_int8_in", 1)))
    q.check("back-to-back", edge(0), advance, pin("valid_in"), valid, pin("valid_out", 1),
            different(pin("d_int32_out"), pin("d_int32_out", 1)))
    # A bubble still samples data. Mask a nonzero C and check the negative product explicitly.
    q.check("masked-bubble", edge(0), advance, valid, negate(pin("valid_in")), negate(pin("valid_out", 1)),
            negate(pin("accum_en")), same(pin("c_int32_in"), bv(19, 32)),
            same(pin("a_int8_in"), bv(255, 64)), same(pin("b_int8_in"), bv(3, 64)),
            same(pin("d_int32_out", 1), bv(-3, 32)),
            different(pin("d_int32_out"), pin("d_int32_out", 1)))

    # The largest expression is at most six retires + six flushes + one final live bit.
    def count(test):
        return select(test, bv(1, 5), bv(0, 5))

    issued, retired, flushed = [], [], []
    steps = [edge(i) for i in range(6)]
    for i in range(6):
        consume = both(negate(pin("reset", i)), pin("enable", i))
        issued.append(count(both(consume, pin("valid_in", i))))
        retired.append(count(both(consume, pin("valid_out", i))))
        flushed.append(count(both(pin("reset", i), pin("valid_out", i))))
    q.check("conservation", *steps,
            different(add(count(valid), *issued), add(*retired, *flushed, count(pin("valid_out", 6)))))

    # A separate reachable six-edge trace includes a stalled result and a reset with a live successor.
    sample = [both(same(pin("a_int8_in", i), bv(8+i, 64)), same(pin("b_int8_in", i), bv(3+2*i, 64)),
                   same(pin("c_int32_in", i), bv(17*i, 32)), pin("accum_en", i), negate(pin("int_saturate", i)))
              for i in range(6)]
    for i in (1, 3, 5):
        sample.extend([negate(pin("reset", i)), pin("enable", i), pin("valid_in", i),
                       same(pin("d_int32_out", i+1), bv((8+i)*(3+2*i)+17*i, 32))])
    q.check("reload", *steps, *sample, reset, negate(pin("reset", 2)), negate(pin("enable", 2)),
            pin("valid_out", 2), negate(pin("valid_in", 2)), pin("valid_out", 3), pin("reset", 4),
            negate(pin("enable", 4)), pin("valid_out", 4), negate(pin("valid_out", 5)), pin("valid_out", 6),
            bitblast=True)
    for direction, b, c in (("positive", -128, 2**31-1), ("negative", 127, -(2**31))):
        for clamp in (True, False):
            d = c if clamp else c + 8*(-128)*b
            q.check(direction + ("-clamp" if clamp else "-wrap"), edge(0), advance, pin("valid_in"),
                    pin("accum_en"), saturate if clamp else negate(saturate),
                    same(pin("a_int8_in"), bv(0x8080808080808080, 64)),
                    same(pin("b_int8_in"), bv((b % 256)*0x0101010101010101, 64)),
                    same(pin("c_int32_in"), bv(c, 32)), pin("valid_out", 1), pin("overflow_out", 1),
                    same(pin("sat_pos_out", 1), str(clamp and c > 0).lower()),
                    same(pin("sat_neg_out", 1), str(clamp and c < 0).lower()), same(pin("d_int32_out", 1), bv(d, 32)))
    return q


def compressor(x, y, z, fourth=None):
    def pair(a, b, c, carry):
        return op("bvxor", a, b, c), op("bvshl", carry, bv(1))

    def majority(a, b, c):
        return pair(a, b, c, f"(bvor (bvand {a} {b}) (bvand {b} {c}) (bvand {a} {c}))")

    if fourth is None:
        return pair(x, y, z, f"(bvor (bvand {x} {y}) (bvand (bvxor {x} {y}) {z}))")
    first, carry = majority(x, y, z)
    return majority(first, fourth, carry)


def reduction():
    q = Batch()
    # First prove both compressor identities for arbitrary 36-bit words.
    q.words("A", "B", "C", "D")
    q.check("compressor3", different(add("A", "B", "C"), add(*compressor("A", "B", "C"))))
    q.check("compressor4", different(add("A", "B", "C", "D"), add(*compressor("A", "B", "C", "D"))))
    q.check("isolate-sum", same(add("A", "B"), "C"), different("A", "(bvsub C B)"), bitblast=True)
    terms = [part(pin("ext_terms_s36"), i, 36) for i in range(9)]
    expected = [extend(part(pin("comb_lane_prod_u16"), i, 16), 20) for i in range(8)]
    expected.append(select(pin("accum_en"), extend(pin("c_int32_in"), 4), bv(0)))
    q.check("lane-map", negate(both(*(same(x, y) for x, y in zip(terms, expected, strict=True)))), bitblast=True)

    # Match each real node to its proven compressor, including input order and both output words.
    lo = [pin("g_int8_csa9."+k) for k in ("s1_lo", "c1_lo")]
    hi = [pin("g_int8_csa9."+k) for k in ("s1_hi", "c1_hi")]
    mid = [pin("g_int8_csa9."+k) for k in ("s2_mid", "c2_mid")]
    last = [pin("csa_sum_final"), pin("csa_carry_final")]
    wide = pin("comb_exact_sum")
    nodes = [(terms[:4], lo), (terms[4:8], hi), (lo+hi, mid), (mid+terms[8:], last)]
    for i, (inputs, outputs) in enumerate(nodes):
        s, c = compressor(*inputs)
        q.check(f"node-{i}", negate(both(same(outputs[0], s), same(outputs[1], c))), bitblast=True)
    q.check("final-add", different(wide, add(*last)), bitblast=True)

    # Compose the same graph symbolically. Each node premise is the proved sum identity solved
    # for the first output. Even summing eight arbitrary INT16 values with INT32 C fits INT36.
    words = {wire: f"w{i}" for i, wire in enumerate(terms+lo+hi+mid+last+[wide])}
    q.words(*words.values())

    def total(inputs):
        return add(*(words[wire] for wire in inputs))

    premises = [same(words[s], op("bvsub", total(inputs), words[c])) for inputs, (s, c) in nodes]
    premises.append(same(words[wide], total(last)))
    q.check("consistent", *premises, different(words[wide], bv(0)), bitblast=True)
    q.check("composition", *premises, different(words[wide], total(terms)), bitblast=True)
    return q


def narrowing():
    q = Batch()
    wide, narrow = pin("comb_exact_sum"), pin("comb_d_int32")
    gt = op("bvsgt", wide, bv(2**31-1))
    lt = op("bvslt", wide, bv(-(2**31)))
    low = part(wide, 0, 32)
    clamp = select(gt, bv(2**31-1, 32), select(lt, bv(-(2**31), 32), low))
    q.check("bounds", negate(both(same(pin("comb_gt_max"), gt), same(pin("comb_lt_min"), lt))))
    q.check("overflow", different(pin("comb_overflow"), different(extend(low, 4), wide)))
    q.check("narrow", different(narrow, select(pin("int_saturate"), clamp, low)))
    q.check("zero", different(pin("comb_zero_sum"), same(wide, bv(0))))
    magnitude = select(op("bvslt", narrow, bv(0, 32)), op("bvneg", narrow), narrow)
    q.check("magnitude", different(pin("comb_abs_u32"), magnitude))
    return q


def lane(index):
    # Split only the right operand. Check that each partition is satisfiable before proving it.
    q = Batch()
    a = part(pin("a_int8_in"), index, 8)
    b = part(pin("b_int8_in"), index, 8)
    product = part(pin("comb_lane_prod_u16"), index, 16)
    for value in range(256):
        fixed = same(b, bv(value, 8))
        expected = op("bvmul", extend(a, 8), extend(bv(value, 8), 8))
        q.check(f"lane-{index}-b-{value}-reachable", fixed, bitblast=True)
        q.check(f"lane-{index}-b-{value}-signed", fixed, different(product, expected), bitblast=True)
    return q


def control(name, mutated):
    """Identical discrepancy queries on the clean source and each isolated, single-edit variant."""
    q = Batch(2)
    if name == "unsigned":
        a, b = [part(pin(x+"_int8_in"), 0, 8) for x in ("a", "b")]
        expected = op("bvmul", extend(a, 8), extend(b, 8))
        actual = part(pin("lane_prod_s16_out", 1), 0, 16)
        fields = {"left": ("(_ BitVec 8)", a), "right": ("(_ BitVec 8)", b),
                  "expected": ("(_ BitVec 16)", expected), "observed": ("(_ BitVec 16)", actual)}
        q.check(name, edge(0), negate(pin("reset")), pin("enable"), pin("valid_in"), pin("valid_out", 1),
                same(pin("a_int8_in"), bv(128, 64)), same(pin("b_int8_in"), bv(127, 64)),
                different(actual, expected), witness=fields if mutated else None)
    elif name == "unheld":
        fields = {"prior": ("Bool", pin("valid_out", 1)), "en": ("Bool", pin("enable", 1)),
                  "offered": ("Bool", pin("valid_in", 1)), "observed": ("Bool", pin("valid_out", 2))}
        q.check(name, edge(0), edge(1), pin("reset"), negate(pin("reset", 1)), negate(pin("enable", 1)),
                pin("valid_in", 1), different(pin("valid_out", 1), pin("valid_out", 2)),
                witness=fields if mutated else None)
    else:
        raise ValueError(f"unknown control {name}")
    return q
