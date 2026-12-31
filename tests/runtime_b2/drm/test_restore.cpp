// SPDX-License-Identifier: Apache-2.0
#include "checkpoint.hpp"

using namespace test;

namespace {

void exact() {
  auto source = Snapshot{}.capture();
  auto board = device();
  auto file = board.open(720);
  auto quota = request(1, 4 * page, 2 * page);
  Region saved;
  {
    auto restored = source.restore(file, quota);
    VERIFY(restored.lease().policy() == FaultPolicy::manual);
    VERIFY(!restored.lease().fault() && !restored.lease().memory().fault_count);
    VERIFY(Checkpoint::capture(restored.lease(), restored.bindings()).encode() == source.encode());
    auto memory = restored.at("M");
    auto input = restored.at("input");
    auto output = restored.at("output");
    auto cache = PageCache(restored.lease());
    auto totals = cache.survey({memory}).totals();
    VERIFY(totals.saved_bytes == 2 * page && totals.absent_bytes == page);
    VERIFY(totals.retained_bytes == page && !totals.accessed_bytes && !totals.dirty_bytes);
    VERIFY(cache.info().evicted_bytes == 2 * page && !cache.info().restored_bytes);
    VERIFY(input.contains(memory) && memory.contains(output));
    VERIFY(restored.at("A").overlaps(output) && output.contains(restored.at("hidden-0")));
    VERIFY(input.address() == *source.view("input").address);
    VERIFY(restored.at("A").address() == input.address() + page - 3);
    VERIFY(output.address() == *source.view("output").address);
    VERIFY(!memory.mapped() && input.mode() == Mode::read && output.mode() == Mode::read_write);
    REJECT(Code::invalid_argument, restored.at("missing"));
    REJECT(Code::access_denied, fill(input, 7));
    REJECT(Code::access_denied, fill(restored.at("W"), 7));
    REJECT(Code::access_denied, restored.at("weights.W").protect(Mode::read_write));
    fill(output.slice(2 * page, 17), 0x93);
    VERIFY(input.slice(2 * page, 17).read() == Bytes(17, 0x93));
    output.protect(Mode::read);
    VERIFY(restored.at("hidden-0").mode() == Mode::read);
    saved = input;
    board.audit();
  }
  VERIFY(!file.cleanup().leases && file.cleanup().objects == 2 && file.cleanup().mappings == 2);
  VERIFY(Checkpoint::inspect(saved.slice(0, page)) == source.read("M", 0, page));
  saved = {};
  auto done = file.cleanup();
  VERIFY(done.leases == 1 && done.objects == 3 && done.mappings == 3 && !done.errors);
  board.audit();
}

void placement() {
  auto source = Snapshot{}.capture();
  auto board = device();
  auto file = board.open(30);
  auto cost = source.totals(StoragePolicy::system);
  VERIFY(cost.system_bytes == 6 * page && !cost.local_bytes);
  RestoreOptions options{};
  options.storage = StoragePolicy::system;
  options.policy = FaultPolicy::prefer_system;
  options.relocate = Placement{100 * page, 200 * page, 4 * page, page, page, true};
  auto relocated = source.restore(file, request(1, 0, cost.system_bytes), options);
  auto lease = relocated.lease();
  VERIFY(lease.policy() == FaultPolicy::prefer_system && !lease.memory().local_bytes);
  VERIFY(relocated.at("W").info().domain == DRM_AIGPU_DOMAIN_SYSTEM);
  auto mapped = lease.mappings();
  VERIFY(mapped.memory.mappings == 3);
  for (std::size_t i = 0; i < 3; ++i) {
    auto base = mapped.mappings[i].address;
    auto end = base + mapped.mappings[i].bytes;
    VERIFY(base >= 101 * page && end <= 199 * page && base % (4 * page) == 0);
    if (i) {
      auto previous = mapped.mappings[i - 1];
      VERIFY(base >= previous.address + previous.bytes + page);
    }
  }
  auto current = Checkpoint::capture(lease, relocated.bindings());
  VERIFY(current.page(0, 0).advice.preferred == Domain::system);
  VERIFY(current.page(0, 2).location == Location::system);
  for (const auto& view : current.views()) {
    VERIFY(current.read(view.name) == source.read(view.name));
  }

  options.storage = StoragePolicy::cold;
  options.policy = FaultPolicy::manual;
  cost = source.totals(options.storage);
  VERIFY(cost.saved_bytes == 5 * page && cost.absent_bytes == page);
  VERIFY(cost.system_bytes == page && cost.local_bytes == 2 * page);
  VERIFY(cost.saved_encoded_bytes == page + 256 + 68);
  auto cold = source.restore(file, request(1, 2 * page, page), options);
  auto cache = PageCache(cold.lease()).info();
  VERIFY(!cache.resident_local && !cache.resident_system);
  VERIFY(cache.saved_bytes == cost.saved_bytes && cache.encoded_bytes == cost.saved_encoded_bytes);
  VERIFY(Checkpoint::inspect(cold.at("input")) == source.read("M"));
  auto converted = Checkpoint::capture(cold.lease(), cold.bindings());
  VERIFY(converted.page(0, 0).advice.preferred == Domain::local);
  VERIFY(converted.page(0, 2).location == Location::saved);
  VERIFY(converted.page(0, 4).location == Location::absent);
  board.audit();
}

void one_page() {
  auto source = reserve();
  auto object = source.allocate(67 * page + 1, Domain::managed);
  object.prefetch(Domain::local);
  fill(object, 77);
  PageCache(source).advise(object, {5, Domain::local, true});
  object.seal();
  auto image = Checkpoint::capture(source, {{"table", object}});
  auto board = device();
  auto file = board.open(10);
  RestoreOptions options{};
  options.storage = StoragePolicy::cold;
  auto result = image.restore(file, request(1, page, 0), options);
  VERIFY(PageCache(result.lease()).info().saved_bytes == 68 * page);
  VERIFY(Checkpoint::inspect(result.at("table")) == Bytes(object.size(), 77));
  VERIFY(result.at("table").mode() == Mode::read);
  result.at("table").slice(67 * page, 1).prefetch(Domain::local);
  VERIFY(result.at("table").slice(67 * page, 1).read() == Bytes(1, 77));
  board.audit();
}

void rollback() {
  auto board = device();
  auto file = board.open(7);
  auto image = Snapshot{}.capture();
  auto quota = request(1, 4 * page, 2 * page, 4);
  DRIVER_ERROR(-EDQUOT, image.restore(file, request(1, 3 * page, 2 * page)));
  DRIVER_ERROR(-EDQUOT, image.restore(file, request(1, 4 * page, 0)));
  REJECT(Code::invalid_argument, image.totals(StoragePolicy(22)));
  RestoreOptions options{};
  options.policy = FaultPolicy(9);
  REJECT(Code::invalid_argument, image.restore(file, quota, options));
  options.policy = FaultPolicy::manual;
  options.relocate = Placement{1, 40960};
  DRIVER_ERROR(-EINVAL, image.restore(file, quota, options));
  VERIFY(!file.cleanup().leases);
  options.relocate = Placement{page, 8 * page};
  DRIVER_ERROR(-ENOSPC, image.restore(file, quota, options));
  auto failed = file.cleanup();
  VERIFY(failed.leases == 1 && failed.objects == 3 && failed.mappings == 1 && !failed.errors);
  VERIFY(!file.snapshot().slices[0].used.queues);
  auto recovered = image.restore(file, quota);
  VERIFY(recovered.lease().info().reservation.queues == 4);
  DRIVER_ERROR(-ENOSPC, image.restore(file, quota));
  VERIFY(Checkpoint::inspect(recovered.at("input")) == image.read("M"));
  board.audit();
}

struct Corruption {
  ag_mock_device* model = nullptr;
  ag_mock_file* client = nullptr;
  std::size_t images = 0;

  Corruption() {
    auto value = resources();
    ag_pci_image image{};
    VERIFY(!ag_mock_image(&value, &image));
    VERIFY(!ag_mock_probe(&image, 4, &model));
    VERIFY(!ag_mock_open(model, 10, false, &client));
  }

  ~Corruption() {
    VERIFY(!ag_mock_close(client));
    VERIFY(!ag_mock_destroy(model));
  }

  static int call(void* pointer, unsigned command, void* payload, std::size_t bytes) {
    auto& state = *static_cast<Corruption*>(pointer);
    auto status = ag_mock_ioctl(state.client, command, payload, bytes);
    if (!status && command == DRM_IOCTL_AIGPU_PAGE_IMAGE) {
      if (!state.images++) {
        // A canonical, same-length literal with different contents.
        auto& image = *static_cast<drm_aigpu_page_image*>(payload);
        image.block.data[0] ^= 1;
        VERIFY(!ag_check_block(&image.block));
      }
    }
    return status;
  }
};

void readback() {
  auto source = Snapshot{}.capture();
  auto intervention = std::make_shared<Corruption>();
  auto file = File::connect({intervention.get(), Corruption::call}, intervention);
  DRIVER_ERROR(-EPROTO, source.restore(file, request()));
  VERIFY(intervention->images == 1);
  auto cleanup = file.cleanup();
  VERIFY(cleanup.objects == 3 && cleanup.mappings == 3 && cleanup.leases == 1 && !cleanup.errors);
  RestoreOptions options{};
  options.readback = false;
  auto restored = source.restore(file, request(), options);
  VERIFY(intervention->images == 1);
  VERIFY(Checkpoint::capture(restored.lease(), restored.bindings()).encode() == source.encode());
  VERIFY(!ag_mock_audit(intervention->model));
}

} // namespace

int main() {
  exact();
  placement();
  one_page();
  rollback();
  readback();
  return pass("checkpoint migration, staging, placement, rollback and aliased ownership");
}
