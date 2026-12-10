# SPDX-License-Identifier: Apache-2.0
"""Independent model of the existing naturally aligned source fragmentation."""

cases = 0
worst = None
for start in range(64):
    for total in range(513):
        cursor, left, count = start, total, 0
        while left:
            n = max(x for x in (1, 2, 4, 8) if x <= left and cursor % x == 0)
            assert cursor % 64 + n <= 64
            cursor, left, count = cursor + n, left - n, count + 1
        assert cursor == start + total and count <= (total >> 3) + 6
        if worst is None or count - (total >> 3) > worst[0]:
            worst = count - (total >> 3), start, total
        cases += 1
assert worst[0] == 5
print(f"P225_ALIGNED_TAG_BUDGET_MODEL_PASS cases={cases} tight_excess={worst[0]} sample={worst[1:]}")
