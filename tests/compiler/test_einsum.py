# SPDX-License-Identifier: Apache-2.0
"""Named-axis typing, contractions, gradients and legal TensorIR composition."""

from random import Random
import unittest

import numpy as np

from aigpu_cc import Builder, InvalidIR, Tensor, TensorType as T, autodiff as ad, reference, rv64
from aigpu_cc.ir import dumps, loads
from aigpu_cc.passes import einsum as es


def fp(shape, dtype="fp32", layout="row"):
    return T(shape, dtype, layout)


def example(expression, *shapes):
    return es.Equation(expression, [fp(shape) for shape in shapes])


def integers(terms):
    def small(term):
        return Tensor.from_array(np.arange(term.type.numel).reshape(term.type.shape) % 5-2, term.type)
    return tuple(small(t) for t in terms)


class Equation(unittest.TestCase):
    def test_named_and_anonymous(self):
        e = example("... c a, b...c , A", (2, 3, 4, 5), (7, 3, 4), (6,))
        self.assertEqual(e.ellipsis, ("@0", "@1"))
        self.assertEqual(e.expression, "...ca,b...c,A->...Aab")
        self.assertEqual(e.output.labels, ("@0", "@1", "A", "a", "b"))
        self.assertEqual(e.output.type, fp((2, 3, 6, 5, 7)))
        self.assertEqual(e.terms[1].labels, ("b", "@1", "c"))
        self.assertEqual(e.summands, 4)
        self.assertEqual(e.products, 5040)
        self.assertEqual(e.boundary(3), ("@0", "@1", "a", "b"))
        self.assertEqual(e.extent("b", 3), 7)
        self.assertEqual(e.digest(), es.Equation(e.expression, [t.type for t in e.terms]).digest())
        with self.assertRaises(TypeError):
            e.sizes["a"] = 4

    def test_diagonal_axes(self):
        term = example("iijii->ij", (2, 2, 3, 2, 2)).terms[0]
        self.assertEqual(term.positions("i"), (0, 1, 3, 4))
        self.assertEqual(term.diagonal, ("i",))
        self.assertEqual(term.unique, ("i", "j"))
        self.assertEqual(term.shape(("j", "i")), (3, 2))
        with self.assertRaises(InvalidIR):
            es.Term(["x"], fp((1,)))
        with self.assertRaises(InvalidIR):
            es.Term(("@9",), fp((1,)))

    def test_broadcast_subsets(self):
        e = example("ij,iij,jm->im", (2, 1), (2, 2, 1), (3, 4))
        self.assertEqual(e.boundary(3), ("i", "j"))
        self.assertEqual(e.extent("j", 3), 1)
        self.assertEqual(e.extent("j", 7), 3)
        with self.assertRaises(InvalidIR):
            e.extent("m", 3)
        with self.assertRaises(InvalidIR):
            e.boundary(8)

    def test_scalars_and_reduced_ellipsis(self):
        self.assertEqual(example("", ()).expression, "->")
        scalar = example("...a,a...->", (2, 3, 4), (4, 3))
        p = es.Plan(scalar)
        case = es.Case(scalar, *integers(scalar.terms))
        program = es.Program(p)
        self.assertEqual(scalar.summands, 24)
        self.assertTrue(program.check(case, program.interpret(case)).exact)
        a, b = [x.array() for x in case.arguments]
        self.assertEqual(case.expected.output.array().item(), np.einsum("ija,aj->", a, b))
        for text in ("...->", "->...", "...", "   "):
            self.assertEqual(example(text, ()).output.type, fp(()))

    def test_rejections(self):
        for text, shapes in (
                (None, [()]), ("λ", [(1,)]), ("x"*4097, [(1,)]), ("...a...->", [(1,)]),
                ("i->...", [()]), ("x", []), ("ab", [(1,)]), ("ij->ik", [(1, 2)]),
                ("iii", [(2, 2, 1)]), ("i,i", [(2,), (3,)]), ("->i", [()]), ("->->", [()]),
                ("x.", [(2,)]), ("x->xx", [(3,)]), ("ij->ji", [(2,), (2,)]),
                ("...xy", [(1,)]), ("ij,...jk", [(2, 3), (2, 3, 4, 5)]),
                ("abcd,efghi", [(2,)*4, (2,)*5]), (","*16, [()]*17)):
            with self.subTest(text=text), self.assertRaises(InvalidIR):
                example(text, *shapes)
        for operand in (None, fp((1,), "i8"), np.zeros(2)):
            with self.assertRaises(InvalidIR):
                es.Equation("x", [operand])


class Lowering(unittest.TestCase):
    def test_no_expanded_products(self):
        e = example("bhqd,bhkd->bhqk", (2, 8, 384, 256), (1, 8, 224, 256))
        p = es.Plan(e)
        op, = p.graph().nodes
        group = p.winner.recipe.matrix
        self.assertEqual((group.b, group.m, group.k, group.n), (16, 384, 256, 224))
        self.assertTrue(op.options["transpose_b"])
        self.assertEqual(p.winner.cost.peak, 4*16*384*224)
        self.assertEqual(p.winner.cost.flops, 2*e.products)
        self.assertEqual(p.winner.recipe.reduced, ("d",))

    def test_diagonal_compile_only(self):
        e = example("iii->i", (1500,)*3)
        settings = es.Policy(limits=es.Limits(largest=1 << 35, peak=1 << 36))
        plan = es.Plan(e, settings)
        graph = plan.graph()
        self.assertEqual([n.kind for n in graph.nodes].count("gather"), 2)
        self.assertFalse(graph.constants)
        self.assertLess(len(dumps(graph)), 2048)
        with self.assertRaisesRegex(es.Infeasible, "diagonal"):
            es.Plan(example("ii->i", (50000,)*2), settings)

    def test_rank_eight_batched_scalars(self):
        e = example("abcdefgx,abcdefgx->abcdefg", (1, 2, 1, 2, 1, 2, 1, 3),
                    (2, 1, 2, 1, 2, 1, 2, 3))
        p = es.Plan(e)
        case = es.Case(e, *integers(e.terms))
        program = es.Program(p)
        self.assertTrue(program.check(case, program.interpret(case)).exact)
        self.assertEqual(p.winner.recipe.matrix.b, 128)
        products = [n for n in program.graph.nodes if n.kind == "matmul"]
        self.assertEqual(products[0].type.shape, (128, 1, 1))

    def test_capture_and_shared_gradient(self):
        b = Builder("energy")
        x = b.input("x", (3, 2), "fp16", "column")
        energy = es.einsum(b, "ij,ij->", x, x)
        g = b.finish(energy)
        values = {x: Tensor.from_array(np.arange(6).reshape(3, 2), b.type(x))}
        expected = 2*values[x].array()
        differential = ad.grad(g, x).run(values)
        np.testing.assert_equal(differential.gradients[x].array(), expected)
        self.assertEqual(differential.forward[energy].array(), 55.)
        plan = es.Plan(example("ij,ij->", (3, 2), (3, 2)))
        with self.assertRaises(InvalidIR):
            plan.append(b, x, x)
        self.assertEqual(g, b.finish(energy))

    def test_private_reduction_and_signed_scales(self):
        e = example("ijk,a,->ki", (3, 2, 3), (4,), ())
        plan = es.Plan(e)
        g = plan.graph(names=("first", "second", "factor"))
        self.assertEqual(sum(n.kind == "sum" for n in g.nodes), 2)
        self.assertFalse(any(n.kind == "matmul" for n in g.nodes))
        args = integers(e.terms)
        xs = dict(zip(("first", "second", "factor"), args))
        y = reference.evaluate(g, xs)[g.outputs[0]]
        np.testing.assert_equal(y.array(), es.oracle(e, *args).output.array())
        self.assertGreater(np.count_nonzero(y.array()), 0)

    def test_reduced_product_controls(self):
        e = es.Equation("ik,kj", [fp((2, 3), "fp16"), fp((3, 2), "bf16")])
        for precision in ("fp16", "bf16", "fp32", "auto"):
            plan = es.Plan(e, es.Policy(precision=precision))
            matrix = plan.winner.recipe.matrix
            self.assertEqual(matrix.dtype.value, "fp32" if precision == "auto" else precision)
            self.assertEqual(plan.graph().nodes[-1].type, e.output.type)
        y = es.Plan(es.Equation("x->x", [fp((3,), "fp16")])).graph()
        self.assertEqual(y.nodes[0].kind, "cast")
        column = es.Plan(es.Equation("xy->xy", [fp((1, 2), layout="column")])).graph()
        self.assertEqual(column.nodes[-1].kind, "relayout")

    def test_random_cross_checks(self):
        rng = Random(71)
        for _ in range(30):
            labels = "abcde"[:rng.randint(1, 5)]
            sizes = {k: rng.randint(1, 3) for k in labels}
            terms = ["".join(rng.choices(labels, k=rng.randrange(6))) for _ in range(rng.randint(1, 4))]
            output = [k for k in labels if k in "".join(terms) and rng.randint(0, 1)]
            rng.shuffle(output)
            expression = ",".join(terms)+"->"+"".join(output)
            types = []
            for term in terms:
                extents = {k: rng.choice([1, n, n]) for k, n in sizes.items()}
                shape = tuple(extents[k] for k in term)
                layout = "column" if len(shape) > 1 and rng.randrange(2) else "row"
                types.append(fp(shape, rng.choice(["fp16", "bf16", "fp32"]), layout))
            eq = es.Equation(expression, types)
            plan = es.Plan(eq)
            args = integers(eq.terms)
            expected = np.einsum(expression, *(a.array().astype("f8") for a in args))
            seed = Tensor.from_array(np.arange(expected.size).reshape(expected.shape) % 3-1, eq.output.type)
            case = es.Case(eq, *args, seed=seed)
            np.testing.assert_equal(case.expected.output.array(), expected)
            for i in range(len(plan.frontier)):
                with self.subTest(expression=expression, path=i):
                    program = es.Program(plan, i, gradients=True)
                    self.assertEqual(loads(dumps(program.graph)), program.graph)
                    # Nonzero outputs are integral. Permit either sign of zero.
                    program.check(case, program.interpret(case), rv64.Tolerance(atol=1.e-30)).require()
