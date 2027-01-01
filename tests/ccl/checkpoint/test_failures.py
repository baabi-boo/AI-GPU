# SPDX-License-Identifier: Apache-2.0
"""Publication boundaries, collective failure ordering and recoverability after interruption."""

from concurrent.futures import ThreadPoolExecutor
import errno
import os
import stat
from threading import Barrier
from unittest.mock import patch

import aigpu_ccl as c
import aigpu_ccl.checkpoint as v
import aigpu_ccl.managed as m
from aigpu_ccl.checkpoint import collective, frames
from managed_case import schema, tensors
from vault_case import Local


class Failures(Local):
    def test_shared_directory_required(self):
        _, plan, inputs, entry = self.publish()
        other = v.Vault.create(self.path / "other")
        owners = [self.vault, other, self.vault]
        self.reject(lambda i: owners[i].save(self.groups[i], plan, inputs[i], expected=1),
                    (ValueError,))
        self.assertEqual(self.vault.catalog().lookup(), entry)
        self.assertEqual(other.catalog().latest, 0)
        self.assertFalse(other.collect())

    def test_inconsistent_options(self):
        _, plan, inputs, entry = self.publish()
        for options in ({"encoding": v.Encoding(8192)}, {"label": "elsewhere"},
                        {"leader": 1}, {"generation": 1}, {"expected": 2}):
            with self.subTest(change=options):
                self.reconnect()
                self.reject(lambda i: self.vault.save(
                    self.groups[i], plan, inputs[i], **({"expected": 1, **(options if i else {})})),
                    (ValueError,))
        self.assertEqual(self.vault.catalog().lookup(), entry)

    def test_conflicts(self):
        _, plan, inputs, first = self.publish(label="protected")
        for options in ({"expected": 1, "label": "protected"}, {"expected": 0},
                        {"expected": 1, "generation": 0}):
            self.reconnect()
            self.reject(lambda i: self.vault.save(self.groups[i], plan, inputs[i], **options),
                        (v.Conflict,))
            self.assertEqual(self.vault.catalog().lookup(), first)
            self.assertFalse(self.vault.collect())
        self.reconnect()
        self.reject(lambda i: self.vault.restore(
            self.groups[i], plan, self.leases[i], generation=0), (v.Conflict,))
        self.reconnect()
        self.reject(lambda i: self.vault.restore(
            self.groups[i], plan, self.leases[i], revision="missing"), (KeyError,))

    def test_wrong_schema_and_budget(self):
        _, plan, inputs, _ = self.publish()
        other = m.Placement.partition(schema(tensors()), self.size)
        self.reject(lambda i: self.vault.restore(
            self.groups[i], other, self.leases[i]), (ValueError,))
        for operation in ("save", "load", "verify"):
            self.reconnect()

            def run(i):
                options = dict(budget=m.Budget(arrays=1) if i == 1 else m.Budget())
                if operation == "save":
                    return self.vault.save(self.groups[i], plan, inputs[i], expected=1, **options)
                if operation == "load":
                    return self.vault.restore(self.groups[i], plan, self.leases[i], **options)
                return self.vault.verify(self.groups[i], **options)

            self.reject(run, (ValueError,))
        self.assertEqual(self.vault.audit().catalog.latest, 1)

    def test_partial_publication(self):
        _, plan, inputs, first = self.publish(leader=2)
        real = frames.write

        def interrupted(directory, nonce, local, values, encoding):
            result = real(directory, nonce, local, values, encoding)
            if local.rank == 1:
                raise OSError(errno.ENOSPC, "test failure after real owner write")
            return result

        with patch.object(frames, "write", interrupted):
            self.reject(lambda i: self.vault.save(self.groups[i], plan, inputs[i], expected=1,
                                                  leader=2), (OSError,))
        self.assertEqual(self.vault.catalog().lookup(), first)
        self.assertGreater(len(self.vault.collect()), 0)
        self.reconnect()
        results = self.save(plan, inputs, expected=1)
        self.assertTrue(self.vault.collect(remove=True))
        self.assertEqual(self.vault.audit().catalog.lookup(), results[0].entry)

    def test_rename_error_and_deferred_cleanup(self):
        _, plan, inputs, first = self.publish()
        self.vault.resize(v.Retention(1), generation=1)
        with patch.object(os, "replace", side_effect=OSError(errno.EIO, "catalog replace")):
            self.reject(lambda i: self.vault.save(
                self.groups[i], plan, inputs[i], expected=1), (OSError,))
        audit = self.vault.audit()
        self.assertEqual(audit.catalog.lookup(), first)
        self.assertTrue(any(orphan.temporary for orphan in audit.orphans))
        self.vault.collect(remove=True)
        self.reconnect()
        real = os.unlink

        def blocked(name, *args, **kwargs):
            if name == first.manifest:
                raise PermissionError("defer manifest cleanup")
            return real(name, *args, **kwargs)

        with patch.object(os, "unlink", blocked):
            saved = self.save(plan, inputs, expected=1, leader=1)
        self.assertEqual([result.deferred for result in saved], [(), (first.manifest,), ()])
        self.assertEqual([item.name for item in self.vault.collect(remove=True)], [first.manifest])
        self.assertEqual(self.vault.audit().catalog.earliest, 2)

    def test_uncertain_commit(self):
        values, plan, inputs, first = self.publish()
        self.vault.resize(v.Retention(1), generation=1)
        original = os.fsync
        syncs = 0

        def fsync(fd):
            nonlocal syncs
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                syncs += 1
                if syncs == 2:
                    raise OSError(errno.EIO, "post-rename directory sync")
            return original(fd)

        with patch.object(os, "fsync", fsync):
            errors = self.reject(lambda i: self.vault.save(
                self.groups[i], plan, inputs[i], expected=1), (v.CommitUncertain,))
        self.assertIsInstance(errors[0], v.CommitUncertain)
        self.assertEqual(errors[0].catalog, self.vault.catalog())
        self.assertEqual(self.vault.catalog().latest, 2)
        self.assertEqual(set(first.files()), {item.name for item in self.vault.collect(remove=True)})
        self.reconnect()
        self.check(plan, values, self.restore(plan))

    def test_announcement_failure(self):
        values, plan, inputs, _ = self.publish()
        original = collective._announce

        def interrupt(tx, leader, nonce):
            if tx.rank == leader:
                raise OSError("simulated loss after catalog commit")
            return original(tx, leader, nonce)

        with patch.object(collective, "_announce", interrupt):
            errors = self.reject(lambda i: self.vault.save(
                self.groups[i], plan, inputs[i], expected=1, leader=2), (v.Published,))
        self.assertIsInstance(errors[2], v.Published)
        self.assertEqual(errors[2].publication.latest, self.vault.catalog().lookup())
        self.assertEqual(self.vault.catalog().latest, 2)
        self.reconnect()
        self.check(plan, values, self.restore(plan))

    def test_full_destination(self):
        _, plan, _, _ = self.publish()
        dest = v.Vault.create(self.path / "small", policy=v.Retention(bytes=128))
        self.reject(lambda i: self.vault.rewrite(
            self.groups[i], plan, expected=0, destination=dest), (v.Full,))
        self.assertEqual(dest.catalog().latest, 0)
        self.assertEqual(len(dest.collect(remove=True)), self.size)
        self.assertEqual(self.vault.audit().catalog.latest, 1)

    def test_competing_process_groups(self):
        values, plan, inputs, first = self.publish()
        groups = [self.groups]
        self.reconnect()
        groups.append(self.groups)
        start = Barrier(2 * self.size)

        def attempt(team, rank):
            vault = v.Vault(self.vault.path)
            start.wait(timeout=10)
            return vault.save(groups[team][rank], plan, inputs[rank], expected=first.number,
                              label=f"team-{team}", leader=team)

        with ThreadPoolExecutor(max_workers=2*self.size) as pool:
            jobs = [[pool.submit(attempt, team, rank) for rank in range(self.size)] for team in [0, 1]]
            successes = [all(not job.exception(timeout=60) for job in row) for row in jobs]
        self.assertIn(successes, ([True, False], [False, True]))
        winner = successes.index(True)
        loser = 1 - winner
        self.assertEqual(self.vault.catalog().lookup().label, f"team-{winner}")
        self.assertIsInstance(jobs[loser][loser].exception(), v.Conflict)
        for job in jobs[loser]:
            self.assertIsInstance(job.exception(), (v.Conflict, c.CollectiveError))
        self.assertEqual(self.vault.audit().orphans, ())
        self.reconnect()
        self.check(plan, values, self.restore(plan))
