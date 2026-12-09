// SPDX-License-Identifier: Apache-2.0
#ifndef AIGPU_EXPERIMENTAL_DXA_COLD_KPAIR_CLIENT_H
#define AIGPU_EXPERIMENTAL_DXA_COLD_KPAIR_CLIENT_H

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <variant>

namespace vortex::dxa::cold_kpair {

inline constexpr std::uint32_t source_begin = 0x240;
inline constexpr std::uint32_t frame_begin = 0x25f;
inline constexpr std::uint32_t source_end = 0x300;
inline constexpr std::uint32_t destination = 0x300;
inline constexpr std::size_t beat_bytes = 64;
inline constexpr std::size_t source_beats = 3;
inline constexpr std::size_t max_frame_bytes = source_end - frame_begin;

enum class DestinationSlot { primary, secondary };
enum class FrameCodec { gzip, lz4, snappy };
struct FrameCheck {
    FrameCodec codec=FrameCodec::gzip;
    std::optional<std::uint32_t> decoded_crc32;
};
inline constexpr std::uint32_t secondary_destination = 0x340;
constexpr std::uint32_t result_address(DestinationSlot slot) {
    return slot==DestinationSlot::secondary ? secondary_destination : destination;
}

using Beat = std::array<std::uint8_t, beat_bytes>;

struct Identity {
    std::uint32_t epoch;
    std::uint32_t prepare_id;
    std::uint8_t import_tag;
    std::uint8_t descriptor;
    std::uint8_t export_tag;
    std::uint8_t verify_tag;
};

// Drive only the named public host command. Addresses not exposed by the
// fixed tile are deliberately not part of Compute, Authorize or Verify.
struct Prepare { std::uint32_t id; };
struct BootStart { std::uint32_t id; };
struct BootData { std::uint32_t id, address; Beat bytes; };
struct Import {
    std::uint32_t epoch;
    std::uint64_t address;
    std::uint32_t bytes;
    std::uint8_t tag;
    std::uint32_t decoded_crc32=0;
    FrameCodec codec=FrameCodec::gzip;
    bool crc_present=false;
};
struct Compute { std::uint32_t epoch; std::uint8_t descriptor; };
struct Authorize { std::uint32_t epoch; DestinationSlot slot; };
struct Export { std::uint32_t epoch; std::uint8_t descriptor, tag; };
struct Verify { std::uint32_t epoch; std::uint8_t descriptor, export_tag, tag; };

using Command = std::variant<Prepare,BootStart,BootData,Import,Compute,Authorize,Export,Verify>;
struct Offer { std::uint32_t generation; Command command; };

// Typed public receipt fields used by this client, selected at the actual device-side
// valid/ready edge. Adapter readiness never comes from live status alone.
struct PrepareReport {
    std::uint32_t id;
    std::uint8_t status, stock_seen, alloc_status, query_status;
};
struct BootReport {
    std::uint32_t id;
    std::uint8_t status, committed, verified;
    bool fault_address_valid;
    std::uint32_t fault_address;
};
struct ImportReport {
    std::uint32_t epoch;
    std::uint8_t tag, status, de_status, gzip_status, tmem_paid, row_qualified;
    bool de_paid;
    bool raw_codec_paid=false, raw_decoder_paid=false;
    std::uint8_t raw_codec_status=0, raw_decoder_status=0;
    FrameCodec record_codec=FrameCodec::gzip;
};
struct ComputeReport {
    std::uint32_t epoch;
    std::uint8_t descriptor, status, store_status, write_mask;
    bool tile_paid, array_paid, store_paid;
};
struct AuthorizeReport {
    std::uint32_t epoch;
    std::uint8_t tag, status, config_status;
    bool config_paid;
};
struct ExportReport {
    std::uint32_t epoch;
    std::uint64_t dst;
    std::uint8_t descriptor, tag, status, bytes, write_status;
    bool write_paid, write_error, write_corrected;
};
struct VerifyReport {
    std::uint32_t epoch;
    std::uint64_t dst;
    std::uint8_t descriptor, export_tag, tag, status, bytes, config_status, read_status;
    bool config_paid, read_paid, read_error, read_corrected;
};
struct ResultPacket {
    std::uint32_t epoch;
    std::uint64_t dst;
    std::uint8_t descriptor, export_tag, verify_tag;
    Beat bytes;
};
using Receipt = std::variant<PrepareReport,BootReport,ImportReport,ComputeReport,AuthorizeReport,ExportReport,VerifyReport>;

enum class ReportKind { prepare, boot, import_frame, compute, authorize, export_result, verify };
enum class Outcome { running, complete, device_failure, protocol_fault };
enum class WriteErrorPolicy { stop_on_report, wait_for_stock_close };
enum class ResultPolicy { metadata_only, require_paid_payload };

struct Observations {
    bool allocation_live, source_open, published, dest_grant_live, write_close_complete, protocol_fault;
    std::uint32_t published_epoch;
};

// One dedicated, reset-delimited endpoint. Do not route offers between clients.
// An exact copied offer is valid only at that endpoint.
// One reset-delimited reference to an optional modeled tile. The caller
// owns external clock/reset. This client has no reuse or software memory
// authority, and reports never stand in for device data.
class Client final {
public:
    Client(const Client&)=delete;
    Client& operator=(const Client&)=delete;
    Client(Client&&) noexcept;
    Client& operator=(Client&&)=delete;

    static std::optional<Client> create(Identity, const std::uint8_t* frame, std::size_t bytes,
                                        WriteErrorPolicy=WriteErrorPolicy::stop_on_report,
                                        ResultPolicy=ResultPolicy::metadata_only,
                                        DestinationSlot=DestinationSlot::primary,FrameCheck={});

    Outcome outcome() const { return outcome_; }
    const std::optional<Receipt>& last_report() const { return last_report_; }
    std::optional<Offer> present() const;
    std::optional<ReportKind> response_ready() const;
    bool result_ready() const { return phase_==Phase::result_response; }
    bool receive_result(const ResultPacket&);
    bool failed_write_close_owed() const { return phase_==Phase::failed_write_close; }

    // Only call these for real edge payments. Commit any taken command
    // before delivering the corresponding registered receipt.
    bool accept(const Offer&, std::optional<std::uint32_t> boot_next_address={});
    bool receive(const Receipt&);
    // Observe the just-sampled edge, after command and receipt payments.
    // A late diagnostic does not erase an already owned report.
    void observe(const Observations&, bool retained_offer=false);

private:
    enum class Phase {
        prepare_offer, prepare_response, allocation_witness, boot_offer, boot_data, boot_response,
        source_witness, import_offer, import_response, import_witness,
        compute_offer, compute_response, authorize_offer, authorize_response, grant_witness,
        export_offer, export_response, verify_offer, verify_response, close_witness, failed_write_close, result_response, terminal
    };
    Client(Identity id,std::size_t bytes,WriteErrorPolicy policy,ResultPolicy result,DestinationSlot slot,FrameCheck check)
        : id_(id),bytes_(bytes),write_error_policy_(policy),result_policy_(result),slot_(slot),frame_check_(check) {}
    void advance(Phase);
    bool fail(Outcome);

    Identity id_;
    std::size_t bytes_;
    std::array<Beat, source_beats> payload_{};
    Phase phase_=Phase::prepare_offer;
    Outcome outcome_=Outcome::running;
    std::uint32_t generation_=1;
    unsigned next_beat_=0;
    std::optional<Receipt> last_report_;
    bool stop_pending_=false;
    WriteErrorPolicy write_error_policy_;
    ResultPolicy result_policy_;
    DestinationSlot slot_;
    FrameCheck frame_check_;
};

} // namespace vortex::dxa::cold_kpair
#endif
