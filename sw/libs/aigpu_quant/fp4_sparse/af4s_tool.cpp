// SPDX-License-Identifier: Apache-2.0
#include "af4s.hpp"

#include <cerrno>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <utility>

namespace {
namespace af4s = aigpu::quant::af4s;

af4s::Bytes read_bytes(const std::string& path, std::size_t max_size) {
    std::ifstream in(path, std::ios::binary);
    if (!in)
        throw std::runtime_error("cannot read " + path);
    af4s::Bytes data(max_size + 1);
    in.read(reinterpret_cast<char*>(data.data()), static_cast<std::streamsize>(data.size()));
    const auto got = static_cast<std::size_t>(in.gcount());
    if (in.bad() || (in.fail() && !in.eof()))
        throw std::runtime_error("read failed: " + path);
    if (got > max_size)
        throw std::runtime_error("input exceeds AF4S frame size limit: " + path);
    data.resize(got);
    return data;
}

// C11's exclusive create mode prevents accidental replacement even if
// something creates a destination after the unpack preflight.
class NewOutput {
public:
    explicit NewOutput(std::string path) : path_(std::move(path)), file_(std::fopen(path_.c_str(), "wbx")) {
        if (!file_) {
            const int error = errno;
            throw std::runtime_error("cannot create " + path_ + ": " + std::strerror(error));
        }
    }

    NewOutput(const NewOutput&) = delete;
    NewOutput& operator=(const NewOutput&) = delete;

    ~NewOutput() {
        if (file_) std::fclose(file_);
    }

    void write(const af4s::Bytes& bytes) {
        if (std::fwrite(bytes.data(), 1, bytes.size(), file_) != bytes.size())
            throw std::runtime_error("write failed: " + path_);
    }

    void finish() {
        std::FILE* closed = file_;
        file_ = nullptr;
        if (std::fclose(closed) != 0)
            throw std::runtime_error("close failed: " + path_);
    }

private:
    std::string path_;
    std::FILE* file_;
};

void pack(const std::string& weight_path, const std::string& scale_path, const std::string& frame_path) {
    const af4s::Planes planes{
        read_bytes(weight_path, af4s::max_blocks * af4s::weight_bytes_per_block),
        read_bytes(scale_path, af4s::max_blocks),
    };
    const auto frame = af4s::encode(planes);
    NewOutput output(frame_path);
    output.write(frame.bytes);
    output.finish();
    std::cout << "packed blocks=" << planes.block_count() << " plaintext_bytes=" << frame.plain_byte_count
              << " frame_bytes=" << frame.bytes.size() << " smaller="
              << (frame.smaller_than_plain() ? "yes" : "no") << '\n';
}

void unpack(const std::string& frame_path, const std::string& weight_path, const std::string& scale_path) {
    const auto result = af4s::decode(read_bytes(frame_path, af4s::max_frame_bytes));
    // A nonexistent relative filename has no prefix for weakly_canonical to
    // resolve. Start from absolute paths so "out" and "./out" compare equally.
    const auto w = std::filesystem::weakly_canonical(std::filesystem::absolute(weight_path));
    const auto s = std::filesystem::weakly_canonical(std::filesystem::absolute(scale_path));
    if (w == s)
        throw std::invalid_argument("weight and scale destinations must differ");
    if (std::filesystem::exists(w) || std::filesystem::exists(s))
        throw std::invalid_argument("unpack destinations must not already exist");
    NewOutput weights(weight_path);
    NewOutput scales(scale_path);
    weights.write(result.weights);
    scales.write(result.scales);
    weights.finish();
    scales.finish();
    std::cout << "unpacked blocks=" << result.block_count()
              << " weight_bytes=" << result.weights.size() << " scale_bytes=" << result.scales.size() << '\n';
}

} // namespace

int main(int argc, char** argv) {
    if (argc != 5 || (std::string(argv[1]) != "pack" && std::string(argv[1]) != "unpack")) {
        std::cerr << "Usage:\n  af4s pack WEIGHT_BYTES SCALE_BYTES FRAME\n"
                  << "  af4s unpack FRAME WEIGHT_BYTES SCALE_BYTES\n";
        return 2;
    }
    try {
        if (std::string(argv[1]) == "pack")
            pack(argv[2], argv[3], argv[4]);
        else
            unpack(argv[2], argv[3], argv[4]);
    } catch (const std::exception& error) {
        std::cerr << "af4s: " << error.what() << '\n';
        return 1;
    }
}
