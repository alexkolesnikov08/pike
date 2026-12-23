// SPDX-License-Identifier: GPL-3.0-or-later
#include "bitboard.h"
#include "network.h"

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iterator>
#include <limits>
#include <string>
#include <vector>

namespace pike {

namespace {

constexpr std::size_t kHeaderSize = 72;
constexpr std::uint32_t kFormatVersion = 1;
constexpr std::uint32_t kArchB1 = 1;
constexpr std::uint32_t kInputSize = 12 * 64;
constexpr std::uint32_t kOutputSize = 1;
constexpr std::uint32_t kMaxLayers = 16;
constexpr std::uint32_t kMaxHidden = 4096;
constexpr double kKcp = 0.00368208;
constexpr double kEvalClamp = 1500.0;

std::uint32_t read_u32(const std::uint8_t* p) {
    return static_cast<std::uint32_t>(p[0]) | (static_cast<std::uint32_t>(p[1]) << 8) |
           (static_cast<std::uint32_t>(p[2]) << 16) | (static_cast<std::uint32_t>(p[3]) << 24);
}

std::uint64_t read_u64(const std::uint8_t* p) {
    return static_cast<std::uint64_t>(read_u32(p)) |
           (static_cast<std::uint64_t>(read_u32(p + 4)) << 32);
}

float read_f32(const std::uint8_t* p) {
    return std::bit_cast<float>(read_u32(p));
}

// --- SHA-256 (для проверки целостности payload) ---------------------------

constexpr std::array<std::uint32_t, 64> kSha256K = {
    0x428a2f98U, 0x71374491U, 0xb5c0fbcfU, 0xe9b5dba5U, 0x3956c25bU, 0x59f111f1U, 0x923f82a4U,
    0xab1c5ed5U, 0xd807aa98U, 0x12835b01U, 0x243185beU, 0x550c7dc3U, 0x72be5d74U, 0x80deb1feU,
    0x9bdc06a7U, 0xc19bf174U, 0xe49b69c1U, 0xefbe4786U, 0x0fc19dc6U, 0x240ca1ccU, 0x2de92c6fU,
    0x4a7484aaU, 0x5cb0a9dcU, 0x76f988daU, 0x983e5152U, 0xa831c66dU, 0xb00327c8U, 0xbf597fc7U,
    0xc6e00bf3U, 0xd5a79147U, 0x06ca6351U, 0x14292967U, 0x27b70a85U, 0x2e1b2138U, 0x4d2c6dfcU,
    0x53380d13U, 0x650a7354U, 0x766a0abbU, 0x81c2c92eU, 0x92722c85U, 0xa2bfe8a1U, 0xa81a664bU,
    0xc24b8b70U, 0xc76c51a3U, 0xd192e819U, 0xd6990624U, 0xf40e3585U, 0x106aa070U, 0x19a4c116U,
    0x1e376c08U, 0x2748774cU, 0x34b0bcb5U, 0x391c0cb3U, 0x4ed8aa4aU, 0x5b9cca4fU, 0x682e6ff3U,
    0x748f82eeU, 0x78a5636fU, 0x84c87814U, 0x8cc70208U, 0x90befffaU, 0xa4506cebU, 0xbef9a3f7U,
    0xc67178f2U,
};

std::uint32_t rotr(std::uint32_t x, unsigned n) {
    return (x >> n) | (x << (32U - n));
}

void sha256_compress(std::array<std::uint32_t, 8>& h, const std::uint8_t* block) {
    std::array<std::uint32_t, 64> w{};
    for (std::size_t i = 0; i < 16; ++i) {
        w[i] = (static_cast<std::uint32_t>(block[i * 4]) << 24) |
               (static_cast<std::uint32_t>(block[i * 4 + 1]) << 16) |
               (static_cast<std::uint32_t>(block[i * 4 + 2]) << 8) |
               static_cast<std::uint32_t>(block[i * 4 + 3]);
    }
    for (std::size_t i = 16; i < 64; ++i) {
        const std::uint32_t s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
        const std::uint32_t s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    std::uint32_t a = h[0];
    std::uint32_t b = h[1];
    std::uint32_t c = h[2];
    std::uint32_t d = h[3];
    std::uint32_t e = h[4];
    std::uint32_t f = h[5];
    std::uint32_t g = h[6];
    std::uint32_t hh = h[7];
    for (std::size_t i = 0; i < 64; ++i) {
        const std::uint32_t s1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25);
        const std::uint32_t ch = (e & f) ^ (~e & g);
        const std::uint32_t temp1 = hh + s1 + ch + kSha256K[i] + w[i];
        const std::uint32_t s0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22);
        const std::uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
        const std::uint32_t temp2 = s0 + maj;
        hh = g;
        g = f;
        f = e;
        e = d + temp1;
        d = c;
        c = b;
        b = a;
        a = temp1 + temp2;
    }
    h[0] += a;
    h[1] += b;
    h[2] += c;
    h[3] += d;
    h[4] += e;
    h[5] += f;
    h[6] += g;
    h[7] += hh;
}

std::array<std::uint8_t, 32> sha256(const std::uint8_t* data, std::size_t len) {
    std::array<std::uint32_t, 8> h = {0x6a09e667U, 0xbb67ae85U, 0x3c6ef372U, 0xa54ff53aU,
                                      0x510e527fU, 0x9b05688cU, 0x1f83d9abU, 0x5be0cd19U};
    const std::size_t full_blocks = len / 64;
    for (std::size_t i = 0; i < full_blocks; ++i) {
        sha256_compress(h, data + i * 64);
    }
    std::array<std::uint8_t, 128> tail{};
    const std::size_t rem = len % 64;
    if (rem != 0) {
        std::memcpy(tail.data(), data + full_blocks * 64, rem);
    }
    tail[rem] = 0x80;
    const std::size_t padded_blocks = (rem < 56) ? 1 : 2;
    const std::uint64_t bit_len = static_cast<std::uint64_t>(len) * 8U;
    const std::size_t len_offset = padded_blocks * 64 - 8;
    for (std::size_t i = 0; i < 8; ++i) {
        tail[len_offset + i] = static_cast<std::uint8_t>((bit_len >> (56 - i * 8)) & 0xffU);
    }
    sha256_compress(h, tail.data());
    if (padded_blocks == 2) {
        sha256_compress(h, tail.data() + 64);
    }
    std::array<std::uint8_t, 32> out{};
    for (std::size_t i = 0; i < 8; ++i) {
        out[i * 4] = static_cast<std::uint8_t>((h[i] >> 24) & 0xffU);
        out[i * 4 + 1] = static_cast<std::uint8_t>((h[i] >> 16) & 0xffU);
        out[i * 4 + 2] = static_cast<std::uint8_t>((h[i] >> 8) & 0xffU);
        out[i * 4 + 3] = static_cast<std::uint8_t>(h[i] & 0xffU);
    }
    return out;
}

float activate(float x, Network::Activation activation) {
    switch (activation) {
    case Network::Activation::Relu:
        return std::max(x, 0.0f);
    case Network::Activation::Silu:
        return x / (1.0f + std::exp(-x));
    case Network::Activation::Gelu:
        return 0.5f * x * (1.0f + std::erf(x * 0.7071067811865475f));
    }
    return x;
}

const char* activation_name(Network::Activation activation) {
    switch (activation) {
    case Network::Activation::Relu:
        return "relu";
    case Network::Activation::Silu:
        return "silu";
    case Network::Activation::Gelu:
        return "gelu";
    }
    return "unknown";
}

void set_error(std::string& error, const char* message) {
    error = message;
}

} // namespace

bool Network::load(const std::string& path, std::string& error) {
    loaded_ = false;
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        set_error(error, "не удалось открыть файл сети");
        return false;
    }
    std::vector<std::uint8_t> data((std::istreambuf_iterator<char>(in)),
                                   std::istreambuf_iterator<char>());
    if (in.bad()) {
        set_error(error, "ошибка чтения файла сети");
        return false;
    }
    if (data.size() < kHeaderSize) {
        set_error(error, "файл сети короче заголовка");
        return false;
    }
    const std::uint8_t* p = data.data();
    if (std::memcmp(p, "PKBN", 4) != 0) {
        set_error(error, "неверный magic сети");
        return false;
    }
    const std::uint32_t version = read_u32(p + 4);
    const std::uint32_t arch = read_u32(p + 8);
    const std::uint32_t activation_code = read_u32(p + 12);
    const std::uint32_t input_size = read_u32(p + 16);
    const std::uint32_t output_size = read_u32(p + 20);
    const std::uint32_t num_layers = read_u32(p + 24);
    const std::uint64_t payload_size = read_u64(p + 32);
    if (version != kFormatVersion) {
        set_error(error, "неподдерживаемая версия формата сети");
        return false;
    }
    if (arch != kArchB1) {
        set_error(error, "неподдерживаемая архитектура сети");
        return false;
    }
    if (activation_code > static_cast<std::uint32_t>(Activation::Gelu)) {
        set_error(error, "неизвестная активация сети");
        return false;
    }
    if (input_size != kInputSize || output_size != kOutputSize) {
        set_error(error, "неожиданные вход/выход сети");
        return false;
    }
    if (num_layers < 2 || num_layers > kMaxLayers) {
        set_error(error, "недопустимое число слоёв сети");
        return false;
    }
    if (payload_size != static_cast<std::uint64_t>(data.size() - kHeaderSize)) {
        set_error(error, "размер payload сети не совпал");
        return false;
    }
    const auto actual_digest = sha256(p + kHeaderSize, data.size() - kHeaderSize);
    if (std::memcmp(actual_digest.data(), p + 40, 32) != 0) {
        set_error(error, "sha256 payload сети не совпал");
        return false;
    }

    std::vector<std::uint32_t> dims;
    dims.push_back(input_size);
    std::vector<std::vector<float>> weights;
    std::vector<std::vector<float>> biases;
    std::size_t offset = kHeaderSize;
    std::uint32_t expected_in = input_size;
    for (std::uint32_t layer = 0; layer < num_layers; ++layer) {
        if (offset + 8 > data.size()) {
            set_error(error, "усечён заголовок слоя сети");
            return false;
        }
        const std::uint32_t out_dim = read_u32(p + offset);
        const std::uint32_t in_dim = read_u32(p + offset + 4);
        offset += 8;
        if (in_dim != expected_in || out_dim == 0) {
            set_error(error, "размеры слоёв сети не стыкуются");
            return false;
        }
        const bool is_last = layer + 1 == num_layers;
        if ((is_last && out_dim != output_size) || (!is_last && out_dim > kMaxHidden)) {
            set_error(error, "недопустимый размер скрытого/выходного слоя");
            return false;
        }
        const std::uint64_t weight_count = static_cast<std::uint64_t>(out_dim) * in_dim;
        const std::uint64_t weight_bytes = weight_count * sizeof(float);
        const std::uint64_t bias_bytes = static_cast<std::uint64_t>(out_dim) * sizeof(float);
        if (weight_count > std::numeric_limits<std::size_t>::max() ||
            weight_bytes + bias_bytes > static_cast<std::uint64_t>(data.size() - offset)) {
            set_error(error, "усечён payload слоя сети");
            return false;
        }
        // В файле веса row-major [out][in] (как в PyTorch Linear); для
        // инференса храним транспонированными [in][out], чтобы вклад входа
        // был непрерывным axpy по всем выходам слоя.
        std::vector<float> w(static_cast<std::size_t>(weight_count));
        for (std::uint32_t j = 0; j < out_dim; ++j) {
            for (std::uint32_t i = 0; i < in_dim; ++i) {
                const std::size_t src_index = static_cast<std::size_t>(j) * in_dim + i;
                const std::size_t dst_index = static_cast<std::size_t>(i) * out_dim + j;
                w[dst_index] = read_f32(p + offset + src_index * sizeof(float));
            }
        }
        offset += static_cast<std::size_t>(weight_bytes);
        std::vector<float> b(out_dim);
        for (std::size_t i = 0; i < b.size(); ++i) {
            b[i] = read_f32(p + offset + i * sizeof(float));
        }
        offset += static_cast<std::size_t>(bias_bytes);
        weights.push_back(std::move(w));
        biases.push_back(std::move(b));
        dims.push_back(out_dim);
        expected_in = out_dim;
    }
    if (offset != data.size() || expected_in != output_size) {
        set_error(error, "лишние байты или неверный выход сети");
        return false;
    }

    activation_ = static_cast<Activation>(activation_code);
    dims_ = std::move(dims);
    weights_ = std::move(weights);
    biases_ = std::move(biases);
    scratch_a_.clear();
    scratch_b_.clear();
    loaded_ = true;
    return true;
}

float Network::logit(const Position& pos) const {
    if (!loaded_) {
        return 0.0f;
    }
    const std::uint32_t out0 = dims_[1];
    scratch_a_.resize(out0);
    std::copy(biases_[0].begin(), biases_[0].end(), scratch_a_.begin());
    const float* w0 = weights_[0].data();

    const Color us = pos.side_to_move();
    const Color them = ~us;
    const int flip = (us == BLACK) ? 56 : 0;
    const auto add_pieces = [&](int plane, Bitboard bb) {
        while (bb != 0) {
            const Square sq = pop_lsb(bb);
            const std::size_t feature =
                static_cast<std::size_t>(plane * SQUARE_NB + (int(sq) ^ flip));
            const float* row = w0 + feature * out0;
            for (std::uint32_t j = 0; j < out0; ++j) {
                scratch_a_[j] += row[j];
            }
        }
    };
    for (int pt = 0; pt < PIECE_TYPE_NB; ++pt) {
        const PieceType piece_type = static_cast<PieceType>(pt);
        add_pieces(pt, pos.pieces(us, piece_type));
        add_pieces(6 + pt, pos.pieces(them, piece_type));
    }
    for (std::uint32_t j = 0; j < out0; ++j) {
        scratch_a_[j] = activate(scratch_a_[j], activation_);
    }

    std::vector<float>* src = &scratch_a_;
    std::vector<float>* dst = &scratch_b_;
    const std::size_t num_layers = weights_.size();
    for (std::size_t layer = 1; layer < num_layers; ++layer) {
        const std::uint32_t in_dim = dims_[layer];
        const std::uint32_t out_dim = dims_[layer + 1];
        dst->resize(out_dim);
        std::copy(biases_[layer].begin(), biases_[layer].end(), dst->begin());
        const float* wl = weights_[layer].data();
        for (std::uint32_t i = 0; i < in_dim; ++i) {
            const float input = (*src)[i];
            const float* row = wl + static_cast<std::size_t>(i) * out_dim;
            for (std::uint32_t j = 0; j < out_dim; ++j) {
                (*dst)[j] += row[j] * input;
            }
        }
        if (layer + 1 < num_layers) {
            for (std::uint32_t j = 0; j < out_dim; ++j) {
                (*dst)[j] = activate((*dst)[j], activation_);
            }
        }
        std::swap(src, dst);
    }
    return (*src)[0];
}

int Network::eval_cp(const Position& pos) const {
    const double raw = static_cast<double>(logit(pos)) / kKcp;
    const double clamped = std::clamp(raw, -kEvalClamp, kEvalClamp);
    return static_cast<int>(std::lround(clamped));
}

std::uint64_t Network::parameter_count() const {
    std::uint64_t count = 0;
    for (std::size_t i = 0; i < weights_.size(); ++i) {
        count += static_cast<std::uint64_t>(weights_[i].size());
        count += static_cast<std::uint64_t>(biases_[i].size());
    }
    return count;
}

std::string Network::describe() const {
    if (!loaded_) {
        return "classic";
    }
    std::string out = "B1 ";
    for (std::size_t i = 0; i < dims_.size(); ++i) {
        if (i != 0) {
            out += "->";
        }
        out += std::to_string(dims_[i]);
    }
    out += " ";
    out += activation_name(activation_);
    out += " params=" + std::to_string(parameter_count());
    return out;
}

} // namespace pike
