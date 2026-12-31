# SPDX-License-Identifier: Apache-2.0
"""Opt-in CLI round trip through native Adafactor and categorical loss."""

import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from aigpu_cc import Builder, Tensor, rv64, training as tr
from aigpu_cc.frontend import write_checkpoint
from aigpu_cc.ir import dumps, loads
from aigpu_cc.training.cli import main


def example(root):
    b = Builder("classify")
    x = b.input("x", (3, 3))
    w = b.input("w", (3, 3))
    y = b.input("y", (3,), "i32")
    scores = b.op("matmul", x, w, name="logits")
    loss = tr.cross_entropy(b, scores, y, name="loss")
    g = b.finish(loss, scores)
    method = tr.Adafactor(power=.75, scale_parameter=False)
    recipe = tr.Recipe(loss, [tr.Group(w, tr.Schedule(.125), method)])
    (root / "graph.json").write_bytes(dumps(g))
    (root / "recipe.json").write_bytes(recipe.dumps())
    write_checkpoint(root / "weights", {w: Tensor.splat(b.type(w), 0.)})
    data = {x: Tensor.from_array(np.eye(3), b.type(x)),
            y: Tensor.from_array(np.arange(3), b.type(y))}
    write_checkpoint(root / "batch", data)
    return tr.Program(g, recipe), data


def command(root, command, *argv):
    stream = io.StringIO()
    args = [command, str(root / "graph.json"), "--recipe", str(root / "recipe.json")]
    with redirect_stdout(stream):
        code = main(args+[str(x) for x in argv])
    if code:
        raise AssertionError(f"{command} returned {code}: {stream.getvalue()}")
    return json.loads(stream.getvalue())


def run(root, env):
    program, _ = example(root)
    joint = root / "training.json"
    snapshot = root / "start"
    emitted = command(root, "emit", "-o", joint)
    assert emitted["program_sha256"] == program.digest
    initialized = command(root, "init", "--checkpoint", root / "weights", "-o", snapshot)
    graph = loads(joint.read_bytes())
    options = rv64.Options(block=8, max_blocks=1)
    module = rv64.compile_native(graph, env, options, timeout_s=420)
    module.write(root / "module")
    common = [
        "--target", "simx-rv64", "--module", root / "module", "--module-sha256", module.digest(),
        "--state", snapshot, "--state-sha256", initialized["state_sha256"],
        "--batch", root / "batch", "--count", 2, "--compare", "--atol", 2.e-6, "--rtol", 1.e-5,
        "--min-updates", 2, "--max-skips", 0, "--min-loss-drop", .05, "--timeout", 300,
    ]
    result = command(root, "run", *common, "--build", env.build, "--runtime", env.runtime,
                     "-o", root / "run")
    replay = command(root, "verify", *common, "--run", root / "run",
                     "--sha256", result["training_sha256"])
    assert result == replay and result["verdict"]["passed"]
    last = program.read(root / "run/final", expected_sha256=result["final_sha256"])
    assert last.clock.steps == 2
    assert set(last.slots["w"]) == {"parameter", "row_square", "column_square"}
    assert program.state_bytes == 60
    print(json.dumps(result, allow_nan=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path)
    parser.add_argument("--build", type=Path, default=Path.cwd())
    options = parser.parse_args()
    env = rv64.Environment.open(options.build, options.runtime)
    with TemporaryDirectory(dir=env.build) as temp:
        run(Path(temp), env)
