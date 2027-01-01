# SPDX-License-Identifier: Apache-2.0

import numpy as np

import aigpu_ccl as c
from aigpu_ccl import embedding as e, ranker as r, sparse as s
from managed_case import Case


DATA = [[1, 2, 1, 3, 4, 0], [0, 4, 3, 4], [2, 1, 0, 3, 2, 3], [0, 1, 4]]
ALL = r.Sessions.from_sequences(DATA, 6, holdout=1)
SCHEME = r.Options(r.Context(3, .5), batch_size=7, negatives=2, temperature=.6, margin=.05, seed=9)
RULE = s.Policy(s.AdamW(amsgrad=True), rate=.24)


class Ranks(Case):
    def trainer(self, options=SCHEME, *, policy=RULE, corpus=ALL, table=None, padding=5):
        table = table if table is not None else e.Table.balanced(corpus.rows, 4, self.size)
        return r.Trainer(s.Optimizer(table, policy, padding=padding), corpus, options)

    def initial(self, trainer, *, seed=45, radius=.5):
        call = c.Call(142)
        result = self.run_ranks(
            lambda i: trainer.initialize(self.groups[i], self.leases[i], seed=seed, radius=radius,
                                         call=call))
        for rank, step in enumerate(result):
            self.receipt(step.receipt, rank, call.tag)
            self.assertEqual(step.state.updates, 0)
            self.assertEqual(step.state.identity, result[0].state.identity)
        return [item.state for item in result]

    def step(self, trainer, states, **options):
        call = c.Call(271)
        results = self.run_ranks(
            lambda i: trainer.step(self.groups[i], states[i], self.leases[i], call=call, **options))
        for i, item in enumerate(results):
            self.receipt(item.receipt, i, call.tag)
            self.assertEqual(item.counts, results[0].counts)
            self.assertEqual(item.observation, results[0].observation)
            self.assertEqual(item.mean, results[0].mean)
            self.assertEqual(item.counts.occurrences, item.observation.occurrences)
            self.assertEqual(item.window.local_size, len(item.local))
        return results

    def fields(self, states):
        rows = sorted(states, key=lambda state: state.interval)
        values = [item.inspect() for item in rows if item.interval[0] < item.interval[1]]
        return {key: np.concatenate([part[key] for part in values]) for key in values[0]}
