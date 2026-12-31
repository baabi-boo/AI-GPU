// SPDX-License-Identifier: Apache-2.0
#include "fixture.h"

#include <pthread.h>
#include <time.h>

static struct ag_verifier *verifier(const struct subject *env, unsigned int capacity) {
  struct ag_verifier_options options = {AG_ATTEST_MAX_LIFETIME_NS, capacity, 0};
  struct ag_verifier *result = NULL;

  CHECK(!ag_verifier_new(&env->identity, options, &result));
  CHECK(result != NULL);
  return result;
}

static struct ag_verifier_stats read_stats(struct ag_verifier *verifier) {
  struct ag_verifier_stats result;

  CHECK(!ag_verifier_snapshot(verifier, &result));
  CHECK(result.issued == result.accepted + result.canceled + result.expired + result.pending);
  CHECK(result.peak_pending >= result.pending);
  CHECK(result.peak_pending <= AG_ATTEST_MAX_PENDING);
  return result;
}

static void test_arguments(void) {
  struct subject env = open_subject();
  const struct ag_verifier_options valid = {AG_ATTEST_MAX_LIFETIME_NS, 1, 0};
  struct ag_verifier_options opts;
  struct ag_pending pending;
  struct drm_aigpu_identity bad = env.identity;
  struct drm_aigpu_evidence evidence;
  struct ag_verifier *ledger = NULL;
  struct ag_claims claims;
  struct ag_verifier_stats stats;

  memset(bad.instance, 0, sizeof(bad.instance));
  CHECK(ag_verifier_new(&bad, valid, &ledger) == -EINVAL);
  CHECK(ag_verifier_new(NULL, valid, &ledger) == -EINVAL);
  CHECK(ag_verifier_new(&env.identity, valid, NULL) == -EINVAL);
  opts = valid;
  opts.capacity = 0;
  CHECK(ag_verifier_new(&env.identity, opts, &ledger) == -EINVAL);
  opts.capacity = AG_ATTEST_MAX_PENDING + 1;
  CHECK(ag_verifier_new(&env.identity, opts, &ledger) == -EINVAL);
  opts = valid;
  opts.lifetime_ns++;
  CHECK(ag_verifier_new(&env.identity, opts, &ledger) == -EINVAL);
  opts.lifetime_ns = 0;
  CHECK(ag_verifier_new(&env.identity, opts, &ledger) == -EINVAL);
  opts = valid;
  opts.reserved = 1;
  CHECK(ag_verifier_new(&env.identity, opts, &ledger) == -EINVAL);
  CHECK(!ledger);
  CHECK(!ag_verifier_new(&env.identity, valid, &ledger));
  CHECK(ag_verifier_issue(NULL, &env.expected, &pending) == -EINVAL);
  CHECK(ag_verifier_issue(ledger, NULL, &pending) == -EINVAL);
  CHECK(ag_verifier_issue(ledger, &env.expected, NULL) == -EINVAL);
  CHECK(ag_verifier_cancel(ledger, 0) == -EINVAL);
  CHECK(ag_verifier_cancel(ledger, 1) == -ENOENT);
  CHECK(ag_verifier_snapshot(NULL, &stats) == -EINVAL);
  CHECK(ag_verifier_snapshot(ledger, NULL) == -EINVAL);
  CHECK(!ag_verifier_issue(ledger, &env.expected, &pending));
  evidence = collect(&env, &pending.challenge);
  CHECK(ag_verifier_finish(NULL, pending.ticket, &evidence, &claims) == -EINVAL);
  CHECK(ag_verifier_finish(ledger, 0, &evidence, &claims) == -EINVAL);
  CHECK(ag_verifier_finish(ledger, pending.ticket, NULL, &claims) == -EINVAL);
  CHECK(ag_verifier_finish(ledger, pending.ticket, &evidence, NULL) == -EINVAL);
  CHECK(ag_verifier_finish(ledger, UINT64_MAX, &evidence, &claims) == -ENOENT);
  CHECK(!ag_verifier_cancel(ledger, pending.ticket));
  CHECK(ag_verifier_finish(ledger, pending.ticket, &evidence, &claims) == -ENOENT);
  stats = read_stats(ledger);
  CHECK(stats.issued == 1 && stats.canceled == 1 && !stats.rejected);
  ag_verifier_destroy(ledger);
  ag_verifier_destroy(NULL);
  end_subject(env);
}

static void test_capacity(void) {
  enum { LIMIT = AG_ATTEST_MAX_PENDING };
  struct subject env = open_subject();
  struct ag_verifier *ledger = verifier(&env, LIMIT);
  struct ag_pending *jobs = calloc(LIMIT, sizeof(*jobs));
  struct ag_verifier_stats stats;
  struct ag_pending extra;
  unsigned int i;

  CHECK(jobs != NULL);
  for (i = 0; i < LIMIT; ++i) {
    unsigned int j;

    env.expected.report_data[0] = i;
    CHECK(!ag_verifier_issue(ledger, &env.expected, &jobs[i]));
    CHECK(jobs[i].ticket == i + 1 && jobs[i].expires_ns);
    CHECK(jobs[i].challenge.report_data[0] == i);
    for (j = 0; j < i; ++j) {
      CHECK(memcmp(jobs[i].challenge.nonce, jobs[j].challenge.nonce, DRM_AIGPU_NONCE_BYTES));
    }
  }
  extra = jobs[0];
  CHECK(ag_verifier_issue(ledger, &env.expected, &extra) == -ENOSPC);
  CHECK(!memcmp(&extra, jobs, sizeof(extra)));
  stats = read_stats(ledger);
  CHECK(stats.issued == LIMIT && stats.pending == LIMIT && stats.peak_pending == LIMIT);
  for (i = 0; i < LIMIT; i += 2) {
    CHECK(!ag_verifier_cancel(ledger, jobs[i].ticket));
    CHECK(ag_verifier_cancel(ledger, jobs[i].ticket) == -ENOENT);
    CHECK(!ag_verifier_issue(ledger, &env.expected, &extra));
    CHECK(extra.ticket > LIMIT);
    CHECK(ag_verifier_cancel(ledger, jobs[i].ticket) == -ENOENT);
    CHECK(!ag_verifier_cancel(ledger, extra.ticket));
  }
  for (i = 1; i < LIMIT; i += 2) {
    struct drm_aigpu_evidence evidence = collect(&env, &jobs[i].challenge);
    struct ag_claims claims;

    CHECK(!ag_verifier_finish(ledger, jobs[i].ticket, &evidence, &claims));
    CHECK(claims.report_data[0] == i);
    CHECK(ag_verifier_finish(ledger, jobs[i].ticket, &evidence, &claims) == -ENOENT);
  }
  stats = read_stats(ledger);
  CHECK(stats.canceled == LIMIT && stats.accepted == LIMIT / 2);
  CHECK(stats.issued == LIMIT * 3 / 2 && !stats.pending && !stats.rejected);
  free(jobs);
  ag_verifier_destroy(ledger);
  end_subject(env);
}

static void test_order(void) {
  struct subject env = open_subject();
  struct ag_verifier *ledger = verifier(&env, 2);
  struct ag_verifier *other = verifier(&env, 2);
  struct ag_pending first;
  struct ag_pending second;
  struct ag_pending unrelated;
  struct drm_aigpu_evidence earlier;
  struct drm_aigpu_evidence later;
  struct ag_claims claims;
  struct ag_verifier_stats stats;

  populate(&env);
  CHECK(!ag_verifier_issue(ledger, &env.expected, &first));
  CHECK(!ag_verifier_issue(ledger, &env.expected, &second));
  CHECK(!ag_verifier_issue(other, &env.expected, &unrelated));
  CHECK(first.ticket == unrelated.ticket);
  earlier = collect(&env, &first.challenge);
  later = collect(&env, &second.challenge);
  CHECK(ag_verifier_finish(other, first.ticket, &earlier, &claims) == -ESTALE);
  CHECK(ag_verifier_finish(ledger, first.ticket, &later, &claims) == -ESTALE);
  CHECK(ag_verifier_finish(ledger, second.ticket, &earlier, &claims) == -ESTALE);
  stats = read_stats(ledger);
  CHECK(stats.rejected == 2 && stats.pending == 2 && !stats.accepted);
  // Neither the caller's expected struct nor an active driver is needed
  // after collection. Freshness is bound to the ticket lifetime.
  memset(&env.expected, 0, sizeof(env.expected));
  end_subject(env);
  CHECK(!ag_verifier_finish(ledger, second.ticket, &later, &claims));
  CHECK(claims.sequence == 2);
  earlier.payload[0] ^= 1;
  CHECK(ag_verifier_finish(ledger, first.ticket, &earlier, &claims) == -EKEYREJECTED);
  CHECK(claims.sequence == 2);
  earlier.payload[0] ^= 1;
  CHECK(!ag_verifier_finish(ledger, first.ticket, &earlier, &claims));
  CHECK(claims.sequence == 1);
  stats = read_stats(ledger);
  CHECK(stats.accepted == 2 && stats.highest_sequence == 2 && stats.rejected == 3);
  CHECK(!stats.pending && !stats.expired);
  ag_verifier_destroy(ledger);
  ag_verifier_destroy(other);
}

static void test_expiration(void) {
  const struct ag_verifier_options options = {1, 1, 0};
  struct subject env = open_subject();
  struct ag_verifier *ledger;
  struct ag_pending job;
  struct drm_aigpu_evidence evidence;
  struct ag_claims claims;
  struct ag_verifier_stats stats;
  unsigned int i;

  CHECK(!ag_verifier_new(&env.identity, options, &ledger));
  for (i = 0; i < 4; ++i) {
    struct timespec now;

    CHECK(!ag_verifier_issue(ledger, &env.expected, &job));
    evidence = collect(&env, &job.challenge);
    CHECK(!clock_gettime(CLOCK_MONOTONIC, &now));
    CHECK((__u64)now.tv_sec * 1000000000 + now.tv_nsec >= job.expires_ns);
    if (!i) {
      CHECK(ag_verifier_finish(ledger, job.ticket, &evidence, &claims) == -ETIMEDOUT);
      CHECK(ag_verifier_finish(ledger, job.ticket, &evidence, &claims) == -ENOENT);
    } else if (i == 1) {
      CHECK(ag_verifier_cancel(ledger, job.ticket) == -ETIMEDOUT);
    }
  }
  stats = read_stats(ledger);
  CHECK(stats.issued == 4 && stats.expired == 4 && !stats.rejected && !stats.pending);
  CHECK(ag_verifier_cancel(ledger, job.ticket) == -ENOENT);
  ag_verifier_destroy(ledger);
  end_subject(env);
}

struct completion {
  pthread_barrier_t *barrier;
  struct ag_verifier *ledger;
  const struct drm_aigpu_evidence *evidence;
  __u64 ticket;
  int cancel;
  int status;
};

static void *compete(void *opaque) {
  struct completion *who = opaque;
  struct ag_claims claims;

  pthread_barrier_wait(who->barrier);
  if (who->cancel) {
    who->status = ag_verifier_cancel(who->ledger, who->ticket);
  } else {
    who->status = ag_verifier_finish(who->ledger, who->ticket, who->evidence, &claims);
  }
  return NULL;
}

static void test_races(void) {
  enum { WORKERS = 8 };
  struct subject env = open_subject();
  struct ag_verifier *ledger = verifier(&env, 1);
  __u64 canceled = 0;
  unsigned int step;

  for (step = 0; step < 16; ++step) {
    struct ag_pending job;
    struct drm_aigpu_evidence evidence;
    struct completion calls[WORKERS];
    pthread_t threads[WORKERS];
    pthread_barrier_t barrier;
    struct ag_verifier_stats stats;
    unsigned int winners = 0;
    unsigned int i;

    CHECK(!ag_verifier_issue(ledger, &env.expected, &job));
    evidence = collect(&env, &job.challenge);
    CHECK(!pthread_barrier_init(&barrier, NULL, WORKERS));
    for (i = 0; i < WORKERS; ++i) {
      calls[i] = (struct completion){&barrier, ledger, &evidence, job.ticket, step & i & 1, 0};
      CHECK(!pthread_create(&threads[i], NULL, compete, &calls[i]));
    }
    for (i = 0; i < WORKERS; ++i) {
      CHECK(!pthread_join(threads[i], NULL));
      if (!calls[i].status) {
        ++winners;
        canceled += calls[i].cancel;
      } else {
        CHECK(calls[i].status == -ENOENT);
      }
    }
    CHECK(!pthread_barrier_destroy(&barrier));
    CHECK(winners == 1);
    stats = read_stats(ledger);
    CHECK(stats.issued == step + 1 && stats.canceled == canceled && !stats.pending);
    CHECK(stats.accepted == stats.issued - canceled && !stats.rejected);
  }
  ag_verifier_destroy(ledger);
  end_subject(env);
}

int main(void) {
  test_arguments();
  test_capacity();
  test_order();
  test_expiration();
  test_races();
  return pass("software challenge ledger");
}
