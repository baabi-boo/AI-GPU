# SPDX-License-Identifier: Apache-2.0
"""Independent decoder weight and adapter examples shared by service checks."""

import numpy as np

from aigpu_serve.adapters import Adapter, Factors
from aigpu_serve.inventory import EMBEDDINGS, HEAD, Inventory


def make_adapter(config, *, seed=700, targets=None, rank=2, stabilized=False, strength=.15,
                 base_model=None):
    rng = np.random.default_rng(seed)
    inventory = Inventory(config)
    names = targets if targets is not None else (
        entry.name.removesuffix(".weight") for entry in inventory if len(entry.shape) == 2
    )
    pairs = {}
    for j, name in enumerate(names):
        rows, cols = inventory[name + ".weight"].shape
        r = rank if rank else j % 3 + 1
        a = rng.normal(0., strength, (r, cols)).astype(np.float32)
        b = rng.normal(0., strength, (rows, r)).astype(np.float32)
        pairs[name] = Factors(a, b, 1 + j % 4, stabilized)
    return Adapter(config, pairs, base_model=base_model)


def merged(values, terms):
    result = {k: v.astype(np.float64) for k, v in values.items()}
    if HEAD not in result:
        result[HEAD] = result[EMBEDDINGS].copy()
    for adapter, coefficient in terms:
        for module, pair in adapter.factors.items():
            scale = pair.alpha / (np.sqrt(pair.rank) if pair.rank_stabilized else pair.rank)
            result[module + ".weight"] += coefficient * scale * (
                pair.b.astype(np.float64) @ pair.a.astype(np.float64)
            )
    return {name: array.astype(np.float32) for name, array in result.items()}
