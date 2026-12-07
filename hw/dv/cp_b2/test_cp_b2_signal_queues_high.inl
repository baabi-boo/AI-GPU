// SPDX-License-Identifier: Apache-2.0
// Verification-only additions to the immutable published two-path fixture.
namespace {

void check_high_setup(Bench& b) {
    for (unsigned path = 0; path < 2; ++path) {
        const auto base = q_base(path);
        const auto head_address = 0x500001000ULL + 128 * path;
        const auto control = ((path + 1) << 2) | (path == 0 ? 1u : 0u);
        b.write(base + 0x08, static_cast<unsigned>(head_address), true);
        b.write(base + 0x0c, static_cast<unsigned>(head_address >> 32), false);
        b.write(base + 0x1c, control, path == 0);
        b.check(b.read(base + 0x00) == static_cast<unsigned>(rings[path]) &&
                b.read(base + 0x04) == static_cast<unsigned>(rings[path] >> 32),
                "selected slot did not retain its full ring base");
        b.check(b.read(base + 0x08) == static_cast<unsigned>(head_address) &&
                b.read(base + 0x0c) == static_cast<unsigned>(head_address >> 32),
                "selected slot did not retain its full head address");
        b.check(b.read(base + 0x10) == static_cast<unsigned>(cmpls[path]) &&
                b.read(base + 0x14) == static_cast<unsigned>(cmpls[path] >> 32),
                "selected slot did not retain its full completion address");
        b.check(b.read(base + 0x18) == 7 && b.read(base + 0x1c) == control,
                "selected slot's size, priority, or enable field differs");
        b.check(b.read(base + 0x20) == 128 && b.read(base + 0x24) == 0 &&
                b.read(base + 0x28) == 0,
                "selected slot's staged tail or initial sequence differs");
    }
}

void check_high_retirement_identity(Bench& b) {
    // Four retirements per path cannot by themselves distinguish two
    // identically valued MMIO mirrors. Only the first path gets a fifth.
    b.add(0, 5);
    b.stage(0, 320);
    b.publish(0);
    b.wait_for([&] { return b.completed == std::array<unsigned, 2>{5, 4}; },
               "asymmetric selected-queue work did not retire");
    b.check(b.read(q_base(0) + 0x28) == 5 && b.read(q_base(1) + 0x28) == 4,
            "selected queue MMIO sequences did not distinguish five/four retirements");
    b.check(b.event_acks == std::array<unsigned, 2>{5, 4} && b.completion_acks == 18,
            "asymmetric queue result was not backed by the real completion writes");
}

void check_high_inactive(Bench& b) {
    for (unsigned qid = 0; qid < 64; ++qid) {
        const auto base = 0x100 + 0x40 * qid;
        if (base == q_base(0) || base == q_base(1))
            continue;
        b.check(b.read(base + 0x00) == 0 && b.read(base + 0x04) == 0 &&
                b.read(base + 0x08) == 0 && b.read(base + 0x0c) == 0 &&
                b.read(base + 0x10) == 0 && b.read(base + 0x14) == 0 &&
                b.read(base + 0x18) == 16 && b.read(base + 0x1c) == 0 &&
                b.read(base + 0x20) == 0 && b.read(base + 0x24) == 0 &&
                b.read(base + 0x28) == 0,
                "active traffic or configuration touched an unbound queue slot");
    }
}

} // namespace
