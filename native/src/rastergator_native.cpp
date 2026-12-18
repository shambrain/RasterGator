// RasterGator native C++17 image kernels.
//
// Two hot paths of the Python image engine are implemented here as dependency-free
// C++ (only pybind11 + the Python C API are needed to build the module):
//
//   * apply_adjustments(img_bgr, adjustments, tone_lut) -> BGR uint8
//       The same non-destructive tone/colour pipeline as engine/adjust.py
//       (exposure, white balance, Lab tone shaping, curves, vibrance, clarity,
//       fade, vignette, sharpen, grain), parallelised across CPU cores.
//   * blend_layer(base, top, mask, opacity, mode) -> BGR uint8
//       All nine blend modes with mask multiplication and opacity, including
//       CIELAB luminosity/color blending.
//
// The Python fallbacks stay in place: if this extension is missing or an input is
// unsupported, RasterGator silently uses NumPy/OpenCV. tests/test_native.py checks
// parity between the C++ kernels and the Python reference implementation.

#include <pybind11/numpy.h>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <random>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace py = pybind11;

#ifndef RG_NATIVE_VERSION
#define RG_NATIVE_VERSION "1.0.0"
#endif

#if defined(_MSC_VER)
#define RG_COMPILER "MSVC " + std::to_string(_MSC_VER)
#elif defined(__clang__)
#define RG_COMPILER "Clang " __clang_version__
#elif defined(__GNUC__)
#define RG_COMPILER "GCC " __VERSION__
#else
#define RG_COMPILER "unknown"
#endif

namespace {

// ----------------------------------------------------------------------------- helpers
float clampf(float v, float lo, float hi) { return v < lo ? lo : (v > hi ? hi : v); }

// Smoothstep matching adjust._sstep
inline float sstep(float x, float a, float b) {
    float t = clampf((x - a) / (b - a + 1e-9f), 0.0f, 1.0f);
    return t * t * (3.0f - 2.0f * t);
}

unsigned detect_threads() {
    if (const char* env = std::getenv("RASTERGATOR_NATIVE_THREADS")) {
        int v = std::atoi(env);
        if (v > 0) return static_cast<unsigned>(std::min(v, 32));
    }
    unsigned n = std::thread::hardware_concurrency();
    if (n == 0) n = 1;
    return std::min(n, 12u);
}

unsigned global_threads() {
    static const unsigned n = detect_threads();
    return n;
}

// Run fn(begin, end) over row chunks in parallel (static partition, no shared state).
template <class F>
void parallel_rows(int rows, F&& fn) {
    unsigned threads = global_threads();
    if (threads <= 1 || rows < 24) {
        fn(0, rows);
        return;
    }
    threads = std::min<unsigned>(threads, static_cast<unsigned>(rows));
    std::vector<std::thread> workers;
    workers.reserve(threads - 1);
    for (unsigned t = 1; t < threads; ++t) {
        int a = static_cast<int>(static_cast<long long>(rows) * t / threads);
        int b = static_cast<int>(static_cast<long long>(rows) * (t + 1) / threads);
        workers.emplace_back([&fn, a, b]() { fn(a, b); });
    }
    int first_end = static_cast<int>(static_cast<long long>(rows) / threads);
    fn(0, first_end);
    for (auto& w : workers) w.join();
}

// ----------------------------------------------------------------------------- colour maths
// sRGB (0..1, non-linear) <-> CIE XYZ (D65) <-> CIELAB (L 0..100, a/b raw).
constexpr float kXn = 0.950456f;
constexpr float kYn = 1.0f;
constexpr float kZn = 1.088754f;

inline float srgb_to_linear(float c) {
    if (c <= 0.04045f) return c / 12.92f;
    return std::pow((c + 0.055f) / 1.055f, 2.4f);
}

inline float linear_to_srgb(float c) {
    if (c <= 0.0031308f) return 12.92f * c;
    return 1.055f * std::pow(c, 1.0f / 2.4f) - 0.055f;
}

inline float lab_f(float t) {
    if (t > 0.008856f) return std::cbrt(t);
    return 7.787f * t + 16.0f / 116.0f;
}

inline float lab_finv(float t) {
    if (t > 0.206893f) return t * t * t;
    return (t - 16.0f / 116.0f) / 7.787f;
}

// RGB in (0..1 sRGB) -> Lab (matching OpenCV's float CIELAB conventions).
inline void rgb_to_lab(float r, float g, float b, float& L, float& A, float& B) {
    float R = srgb_to_linear(r), G = srgb_to_linear(g), Bl = srgb_to_linear(b);
    float X = 0.412453f * R + 0.357580f * G + 0.180423f * Bl;
    float Y = 0.212671f * R + 0.715160f * G + 0.072169f * Bl;
    float Z = 0.019334f * R + 0.119193f * G + 0.950227f * Bl;
    float fx = lab_f(X / kXn), fy = lab_f(Y / kYn), fz = lab_f(Z / kZn);
    L = 116.0f * fy - 16.0f;
    A = 500.0f * (fx - fy);
    B = 200.0f * (fy - fz);
}

// Lab -> linear RGB (values are linear, not yet gamma-encoded or clamped).
inline void lab_to_linear(float L, float A, float B, float& r, float& g, float& b) {
    float fy = (L + 16.0f) / 116.0f;
    float fx = fy + A / 500.0f;
    float fz = fy - B / 200.0f;
    float X = lab_finv(fx) * kXn;
    float Y = lab_finv(fy) * kYn;
    float Z = lab_finv(fz) * kZn;
    r = 3.240479f * X - 1.537150f * Y - 0.498535f * Z;
    g = -0.969256f * X + 1.875992f * Y + 0.041556f * Z;
    b = 0.055648f * X - 0.204043f * Y + 1.057311f * Z;
}

// Lab -> sRGB in 0..1 (gamma encoded and clamped).
inline void lab_to_rgb(float L, float A, float B, float& r, float& g, float& b) {
    float rl, gl, bl;
    lab_to_linear(L, A, B, rl, gl, bl);
    r = clampf(linear_to_srgb(clampf(rl, 0.0f, 1.0f)), 0.0f, 1.0f);
    g = clampf(linear_to_srgb(clampf(gl, 0.0f, 1.0f)), 0.0f, 1.0f);
    b = clampf(linear_to_srgb(clampf(bl, 0.0f, 1.0f)), 0.0f, 1.0f);
}

// ----------------------------------------------------------------------------- gaussian blur (float, single channel)
// Separable Gaussian with BORDER_REFLECT_101 (same border convention as OpenCV's default GaussianBlur).
void gaussian_blur(const float* src, float* dst, int w, int h, float sigma) {
    if (sigma <= 0.0f) {
        std::memcpy(dst, src, sizeof(float) * static_cast<size_t>(w) * h);
        return;
    }
    int radius = std::max(1, static_cast<int>(std::ceil(sigma * 3.25f)));
    std::vector<float> kernel(static_cast<size_t>(radius) * 2 + 1);
    double sum = 0.0;
    for (int k = -radius; k <= radius; ++k) {
        double v = std::exp(-(static_cast<double>(k) * k) / (2.0 * sigma * sigma));
        kernel[k + radius] = static_cast<float>(v);
        sum += v;
    }
    for (float& v : kernel) v = static_cast<float>(v / sum);

    auto reflect = [](int i, int n) {
        if (n <= 1) return 0;
        while (i < 0 || i >= n) {
            if (i < 0) i = -i;
            if (i >= n) i = 2 * n - 2 - i;
        }
        return i;
    };

    std::vector<float> tmp(static_cast<size_t>(w) * h);
    const int r = radius;
    // horizontal pass: rows in parallel
    parallel_rows(h, [&](int y0, int y1) {
        for (int y = y0; y < y1; ++y) {
            const float* row = src + static_cast<size_t>(y) * w;
            float* out = tmp.data() + static_cast<size_t>(y) * w;
            for (int x = 0; x < w; ++x) {
                float acc = 0.0f;
                for (int k = -r; k <= r; ++k) {
                    acc += row[reflect(x + k, w)] * kernel[k + r];
                }
                out[x] = acc;
            }
        }
    });
    // vertical pass: rows in parallel (each output row reads a window of temp rows)
    parallel_rows(h, [&](int y0, int y1) {
        for (int y = y0; y < y1; ++y) {
            float* out = dst + static_cast<size_t>(y) * w;
            std::fill(out, out + w, 0.0f);
            for (int k = -r; k <= r; ++k) {
                const float* row = tmp.data() + static_cast<size_t>(reflect(y + k, h)) * w;
                const float kv = kernel[k + r];
                for (int x = 0; x < w; ++x) out[x] += row[x] * kv;
            }
        }
    });
}

float percentile_linear(std::vector<float> values, float q) {
    if (values.empty()) return 0.0f;
    double idx = static_cast<double>(q) / 100.0 * (static_cast<double>(values.size()) - 1.0);
    size_t lo = static_cast<size_t>(std::floor(idx));
    size_t hi = static_cast<size_t>(std::ceil(idx));
    float frac = static_cast<float>(idx - static_cast<double>(lo));
    std::nth_element(values.begin(), values.begin() + lo, values.end());
    float vlo = values[lo];
    float vhi = vlo;
    if (hi > lo) {
        // nth_element places the element that would be at index hi in [begin+lo+1, end)
        std::nth_element(values.begin() + lo + 1, values.begin() + hi, values.end());
        vhi = values[hi];
    }
    return vlo + (vhi - vlo) * frac;
}

// ----------------------------------------------------------------------------- adjustments
struct AdjParams {
    float exposure = 0, contrast = 0, highlights = 0, shadows = 0, whites = 0, blacks = 0;
    float temperature = 0, tint = 0, vibrance = 0, saturation = 0;
    float clarity = 0, dehaze = 0, sharpen = 0, noise_reduction = 0;
    float fade = 0, vignette = 0, grain = 0;
};

AdjParams read_adjustments(const py::dict& d) {
    AdjParams p;
    auto get = [&](const char* key, float fallback) -> float {
        if (!d.contains(key)) return fallback;
        py::object o = d[key];
        if (o.is_none()) return fallback;
        try {
            return o.cast<float>();
        } catch (const py::cast_error&) {
            return fallback;
        }
    };
    p.exposure = get("exposure", 0.0f);
    p.contrast = get("contrast", 0.0f);
    p.highlights = get("highlights", 0.0f);
    p.shadows = get("shadows", 0.0f);
    p.whites = get("whites", 0.0f);
    p.blacks = get("blacks", 0.0f);
    p.temperature = get("temperature", 0.0f);
    p.tint = get("tint", 0.0f);
    p.vibrance = get("vibrance", 0.0f);
    p.saturation = get("saturation", 0.0f);
    p.clarity = get("clarity", 0.0f);
    p.dehaze = get("dehaze", 0.0f);
    p.sharpen = get("sharpen", 0.0f);
    p.noise_reduction = get("noise_reduction", 0.0f);
    p.fade = get("fade", 0.0f);
    p.vignette = get("vignette", 0.0f);
    p.grain = get("grain", 0.0f);
    return p;
}

py::array_t<uint8_t> apply_adjustments_impl(
    py::array_t<uint8_t, py::array::c_style | py::array::forcecast> img,
    const py::dict& adj,
    py::array_t<float, py::array::c_style | py::array::forcecast> tone_lut) {
    auto buf = img.request();
    if (buf.ndim != 3 || buf.shape[2] != 3) throw std::invalid_argument("image must be HxWx3 BGR uint8");
    if (buf.shape[0] < 2 || buf.shape[1] < 2) throw std::invalid_argument("image must be at least 2x2");
    auto lbuf = tone_lut.request();
    if (lbuf.size != 256) throw std::invalid_argument("tone_lut must have 256 entries");

    const int h = static_cast<int>(buf.shape[0]);
    const int w = static_cast<int>(buf.shape[1]);
    const size_t n = static_cast<size_t>(h) * w;
    const uint8_t* src = static_cast<const uint8_t*>(buf.ptr);
    const float* lut = static_cast<const float*>(lbuf.ptr);
    const AdjParams p = read_adjustments(adj);

    py::array_t<uint8_t> out(py::array::ShapeContainer{h, w, 3});
    auto obuf = out.request();
    uint8_t* dst = static_cast<uint8_t*>(obuf.ptr);

    std::vector<float> L(n), A(n), B(n), T0(n);

    // precomputed coefficients
    const float temp = p.temperature / 100.0f, tint = p.tint / 100.0f;
    const float expo = std::pow(2.0f, p.exposure * 0.85f);
    const float kr = (1.0f + 0.20f * temp + 0.04f * tint) * expo;
    const float kg = (1.0f - 0.12f * tint) * expo;
    const float kb = (1.0f - 0.20f * temp + 0.04f * tint) * expo;

    // ---- Pass 1: display RGB -> Lab, highlight/shadow/white/black shaping
    parallel_rows(h, [&](int y0, int y1) {
        for (int y = y0; y < y1; ++y) {
            size_t row = static_cast<size_t>(y) * w;
            const uint8_t* sp = src + row * 3;
            for (int x = 0; x < w; ++x, sp += 3) {
                const size_t i = row + x;
                float b = sp[0] * (1.0f / 255.0f) * kb;
                float g = sp[1] * (1.0f / 255.0f) * kg;
                float r = sp[2] * (1.0f / 255.0f) * kr;
                // soft shoulder for highlights in display RGB
                float* ch[3] = {&r, &g, &b};
                for (int c = 0; c < 3; ++c) {
                    float v = clampf(*ch[c], 0.0f, 1.4f);
                    if (v > 0.82f) v = 0.82f + (v - 0.82f) / (1.0f + (v - 0.82f) * 2.2f);
                    *ch[c] = clampf(v, 0.0f, 1.0f);
                }
                float l, a, bb;
                rgb_to_lab(r, g, b, l, a, bb);
                float t = clampf(l / 100.0f, 0.0f, 1.0f);
                T0[i] = t;
                if (p.highlights != 0.0f) l += sstep(t, 0.52f, 0.98f) * (p.highlights / 100.0f) * 15.0f;
                if (p.shadows != 0.0f) l += (1.0f - sstep(t, 0.02f, 0.46f)) * (p.shadows / 100.0f) * 16.0f;
                if (p.whites != 0.0f) l += sstep(t, 0.70f, 1.0f) * (p.whites / 100.0f) * 17.0f;
                if (p.blacks != 0.0f) l += (1.0f - sstep(t, 0.0f, 0.30f)) * (p.blacks / 100.0f) * 13.0f;
                L[i] = l;
                A[i] = a;
                B[i] = bb;
            }
        }
    });

    // ---- Dehaze (needs global percentiles of L)
    if (p.dehaze != 0.0f) {
        const float dh = p.dehaze / 100.0f;
        if (dh > 0.0f) {
            float lo = percentile_linear(L, 1.0f) + 6.0f * dh;
            float hi = percentile_linear(L, 99.5f) - 3.0f * dh;
            float scale = 100.0f / std::max(10.0f, hi - lo);
            float chroma = 1.0f + 0.10f * dh;
            parallel_rows(h, [&](int y0, int y1) {
                for (size_t i = static_cast<size_t>(y0) * w, e = static_cast<size_t>(y1) * w; i < e; ++i) {
                    L[i] = (L[i] - lo) * scale;
                    A[i] *= chroma;
                    B[i] *= chroma;
                }
            });
        } else {
            float lmul = 1.0f + 0.14f * dh;
            float loff = (-dh) * 9.0f;
            float cmul = 1.0f + 0.16f * dh;
            parallel_rows(h, [&](int y0, int y1) {
                for (size_t i = static_cast<size_t>(y0) * w, e = static_cast<size_t>(y1) * w; i < e; ++i) {
                    L[i] = L[i] * lmul + loff;
                    A[i] *= cmul;
                    B[i] *= cmul;
                }
            });
        }
    }

    // ---- Contrast, tone curve, colour controls
    const float c = 1.0f + 0.70f * p.contrast / 100.0f;
    const float tanh092 = std::tanh(0.92f);
    const float sat = 1.0f + p.saturation / 100.0f;
    const float vib = p.vibrance / 100.0f;
    parallel_rows(h, [&](int y0, int y1) {
        for (size_t i = static_cast<size_t>(y0) * w, e = static_cast<size_t>(y1) * w; i < e; ++i) {
            float l = L[i];
            if (p.contrast != 0.0f) {
                l = 50.0f + (l - 50.0f) * c;
                if (c > 1.1f) l = 50.0f + 50.0f * std::tanh((l - 50.0f) / 50.0f * 0.92f) / tanh092;
            }
            // tone curve: np.interp(clip(L,0,100)*2.55, arange(256), lut) / 2.55
            float pos = clampf(l, 0.0f, 100.0f) * 2.55f;
            int i0 = static_cast<int>(pos);
            if (i0 > 255) i0 = 255;
            int i1 = std::min(255, i0 + 1);
            float frac = pos - static_cast<float>(i0);
            if (frac < 0.0f) frac = 0.0f;
            l = (lut[i0] + (lut[i1] - lut[i0]) * frac) / 2.55f;

            float a = A[i], b = B[i];
            float chroma = std::sqrt(a * a + b * b);
            float cscale = sat;
            if (vib != 0.0f) {
                cscale *= 1.0f + vib * (0.55f - clampf(chroma / 110.0f, 0.0f, 1.0f) * 0.4f);
            }
            a *= cscale;
            b *= cscale;
            if (p.temperature != 0.0f) b += temp * 3.2f * (1.5f - T0[i]);
            if (p.tint != 0.0f) a -= tint * 3.4f * (1.3f - T0[i] * 0.5f);
            L[i] = l;
            A[i] = a;
            B[i] = b;
        }
    });

    // ---- Clarity (unsharp mask on L)
    if (p.clarity != 0.0f) {
        float sig = std::max(3.0f, std::min(static_cast<float>(h), static_cast<float>(w)) / 110.0f);
        std::vector<float> blur(n);
        gaussian_blur(L.data(), blur.data(), w, h, sig);
        const float amount = (p.clarity / 100.0f) * 1.85f;
        parallel_rows(h, [&](int y0, int y1) {
            for (size_t i = static_cast<size_t>(y0) * w, e = static_cast<size_t>(y1) * w; i < e; ++i) {
                L[i] += amount * (L[i] - blur[i]);
            }
        });
    }

    // ---- Fade + vignette
    if (p.fade != 0.0f || p.vignette != 0.0f) {
        const float f = p.fade / 100.0f;
        const float fade_c = 1.0f - 0.16f * f;
        const float v = p.vignette / 100.0f;
        const float inv_w = 1.0f / static_cast<float>(std::max(1, w - 1));
        const float inv_h = 1.0f / static_cast<float>(std::max(1, h - 1));
        parallel_rows(h, [&](int y0, int y1) {
            for (int y = y0; y < y1; ++y) {
                float ny = (static_cast<float>(y) * inv_h - 0.5f) * 2.0f;
                size_t row = static_cast<size_t>(y) * w;
                for (int x = 0; x < w; ++x) {
                    const size_t i = row + x;
                    float l = L[i];
                    if (p.fade != 0.0f) {
                        l += f * 15.0f * (1.0f - T0[i]) * 0.9f;
                        A[i] *= fade_c;
                        B[i] *= fade_c;
                    }
                    if (p.vignette != 0.0f) {
                        float nx = (static_cast<float>(x) * inv_w - 0.5f) * 2.0f;
                        float rad = std::sqrt(nx * nx + ny * ny) / 1.41421356f;
                        l *= 1.0f - v * 0.55f * sstep(rad, 0.35f, 0.95f);
                    }
                    L[i] = l;
                }
            }
        });
    }

    // ---- Sharpen (unsharp mask on L with clamped detail)
    if (p.sharpen != 0.0f) {
        std::vector<float> blur(n);
        gaussian_blur(L.data(), blur.data(), w, h, 1.05f);
        const float s = (p.sharpen / 100.0f) * 1.35f;
        parallel_rows(h, [&](int y0, int y1) {
            for (size_t i = static_cast<size_t>(y0) * w, e = static_cast<size_t>(y1) * w; i < e; ++i) {
                float detail = clampf(L[i] - blur[i], -18.0f, 18.0f);
                L[i] += s * detail;
            }
        });
    }

    // ---- Grain (deterministic, blurred Gaussian noise on L)
    if (p.grain != 0.0f) {
        std::vector<float> noise(n);
        std::mt19937 rng(1337u);
        std::normal_distribution<float> dist(0.0f, 1.0f);
        for (size_t i = 0; i < n; ++i) noise[i] = dist(rng);
        std::vector<float> blurred(n);
        gaussian_blur(noise.data(), blurred.data(), w, h, 0.65f);
        const float g = (p.grain / 100.0f) * 5.5f * 1.6f;
        parallel_rows(h, [&](int y0, int y1) {
            for (size_t i = static_cast<size_t>(y0) * w, e = static_cast<size_t>(y1) * w; i < e; ++i) {
                L[i] = clampf(L[i] + blurred[i] * g, 0.0f, 100.0f);
            }
        });
    }

    // ---- Clamp L, Lab -> sRGB -> uint8
    parallel_rows(h, [&](int y0, int y1) {
        for (int y = y0; y < y1; ++y) {
            size_t row = static_cast<size_t>(y) * w;
            uint8_t* op = dst + row * 3;
            for (int x = 0; x < w; ++x, op += 3) {
                const size_t i = row + x;
                float r, g, b;
                lab_to_rgb(clampf(L[i], 0.0f, 100.0f), A[i], B[i], r, g, b);
                op[0] = static_cast<uint8_t>(clampf(b * 255.0f + 0.5f, 0.0f, 255.0f));
                op[1] = static_cast<uint8_t>(clampf(g * 255.0f + 0.5f, 0.0f, 255.0f));
                op[2] = static_cast<uint8_t>(clampf(r * 255.0f + 0.5f, 0.0f, 255.0f));
            }
        }
    });
    return out;
}

// ----------------------------------------------------------------------------- blend layer
enum class BlendMode { Normal, Multiply, Screen, Overlay, SoftLight, Darken, Lighten, Luminosity, Color };

BlendMode parse_mode(const std::string& mode) {
    if (mode.empty() || mode == "normal") return BlendMode::Normal;
    if (mode == "multiply") return BlendMode::Multiply;
    if (mode == "screen") return BlendMode::Screen;
    if (mode == "overlay") return BlendMode::Overlay;
    if (mode == "soft_light") return BlendMode::SoftLight;
    if (mode == "darken") return BlendMode::Darken;
    if (mode == "lighten") return BlendMode::Lighten;
    if (mode == "luminosity") return BlendMode::Luminosity;
    if (mode == "color") return BlendMode::Color;
    return BlendMode::Normal;
}

inline float blend_channel(float b, float t, BlendMode mode) {
    switch (mode) {
        case BlendMode::Multiply: return b * t;
        case BlendMode::Screen: return 1.0f - (1.0f - b) * (1.0f - t);
        case BlendMode::Overlay: return b <= 0.5f ? 2.0f * b * t : 1.0f - 2.0f * (1.0f - b) * (1.0f - t);
        case BlendMode::SoftLight: return (1.0f - 2.0f * t) * b * b + 2.0f * t * b;
        case BlendMode::Darken: return std::min(b, t);
        case BlendMode::Lighten: return std::max(b, t);
        default: return t;
    }
}

inline float round_u8(float unit) {
    return std::floor(clampf(unit, 0.0f, 1.0f) * 255.0f + 0.5f);
}

py::array_t<uint8_t> blend_layer_impl(
    py::array_t<uint8_t, py::array::c_style | py::array::forcecast> base_in,
    py::array_t<uint8_t, py::array::c_style | py::array::forcecast> top_in,
    py::object mask_obj,
    float opacity,
    const std::string& mode_str) {
    auto bbuf = base_in.request();
    auto tbuf = top_in.request();
    if (bbuf.ndim != 3 || bbuf.shape[2] != 3 || tbuf.ndim != 3 || tbuf.shape[2] != 3)
        throw std::invalid_argument("base and top must be HxWx3 uint8 images");
    if (bbuf.shape[0] != tbuf.shape[0] || bbuf.shape[1] != tbuf.shape[1])
        throw std::invalid_argument("base and top must share the same shape");
    const int h = static_cast<int>(bbuf.shape[0]);
    const int w = static_cast<int>(bbuf.shape[1]);
    const size_t n = static_cast<size_t>(h) * w;
    const uint8_t* base = static_cast<const uint8_t*>(bbuf.ptr);
    const uint8_t* top = static_cast<const uint8_t*>(tbuf.ptr);
    const BlendMode mode = parse_mode(mode_str);
    opacity = clampf(opacity, 0.0f, 1.0f);

    const uint8_t* mask = nullptr;
    py::array_t<uint8_t, py::array::c_style | py::array::forcecast> mask_arr;
    bool has_mask = false;
    if (!mask_obj.is_none()) {
        mask_arr = mask_obj.cast<py::array_t<uint8_t, py::array::c_style | py::array::forcecast>>();
        auto mbuf = mask_arr.request();
        if (mbuf.ndim != 2 || mbuf.shape[0] != h || mbuf.shape[1] != w)
            throw std::invalid_argument("mask must be HxW uint8");
        mask = static_cast<const uint8_t*>(mbuf.ptr);
        has_mask = true;
    }

    py::array_t<uint8_t> out(py::array::ShapeContainer{h, w, 3});
    auto obuf = out.request();
    uint8_t* dst = static_cast<uint8_t*>(obuf.ptr);

    if (mode == BlendMode::Normal && opacity >= 0.9999f && !has_mask) {
        std::memcpy(dst, top, n * 3);
        return out;
    }

    if (mode == BlendMode::Luminosity || mode == BlendMode::Color) {
        parallel_rows(h, [&](int y0, int y1) {
            for (int y = y0; y < y1; ++y) {
                size_t row = static_cast<size_t>(y) * w;
                const uint8_t* bp = base + row * 3;
                const uint8_t* tp = top + row * 3;
                uint8_t* op = dst + row * 3;
                for (int x = 0; x < w; ++x, bp += 3, tp += 3, op += 3) {
                    const size_t i = row + x;
                    float bb = bp[0] * (1.0f / 255.0f), bg = bp[1] * (1.0f / 255.0f), br = bp[2] * (1.0f / 255.0f);
                    float tb = tp[0] * (1.0f / 255.0f), tg = tp[1] * (1.0f / 255.0f), tr = tp[2] * (1.0f / 255.0f);
                    float lb, la, lbb, lt, ta, tb2;
                    rgb_to_lab(br, bg, bb, lb, la, lbb);
                    rgb_to_lab(tr, tg, tb, lt, ta, tb2);
                    float r, g, b;
                    if (mode == BlendMode::Luminosity) {
                        // L from top, a/b from base (matches cv2 BGR2LAB float conventions)
                        // NB: base Lab values are reused as-is; OpenCV offsets cancel in Lab2BGR.
                        lab_to_rgb(lt, la, lbb, r, g, b);
                    } else {
                        lab_to_rgb(lb, ta, tb2, r, g, b);
                    }
                    uint8_t blended[3] = {
                        static_cast<uint8_t>(round_u8(b)),
                        static_cast<uint8_t>(round_u8(g)),
                        static_cast<uint8_t>(round_u8(r)),
                    };
                    float a = opacity * (has_mask ? mask[i] * (1.0f / 255.0f) : 1.0f);
                    for (int c = 0; c < 3; ++c) {
                        float v = bp[c] * (1.0f - a) + blended[c] * a;
                        op[c] = static_cast<uint8_t>(v + 0.5f);
                    }
                }
            }
        });
        return out;
    }

    parallel_rows(h, [&](int y0, int y1) {
        for (int y = y0; y < y1; ++y) {
            size_t row = static_cast<size_t>(y) * w;
            const uint8_t* bp = base + row * 3;
            const uint8_t* tp = top + row * 3;
            uint8_t* op = dst + row * 3;
            for (int x = 0; x < w; ++x, bp += 3, tp += 3, op += 3) {
                const size_t i = row + x;
                float a = opacity * (has_mask ? mask[i] * (1.0f / 255.0f) : 1.0f);
                for (int c = 0; c < 3; ++c) {
                    float b = bp[c] * (1.0f / 255.0f);
                    float t = tp[c] * (1.0f / 255.0f);
                    float blended = round_u8(blend_channel(b, t, mode));
                    float v = bp[c] * (1.0f - a) + blended * a;
                    op[c] = static_cast<uint8_t>(v + 0.5f);
                }
            }
        }
    });
    return out;
}

py::dict native_info() {
    py::dict d;
    d["name"] = "RasterGator Native";
    d["version"] = RG_NATIVE_VERSION;
    d["compiler"] = std::string(RG_COMPILER);
    d["threads"] = global_threads();
    d["kernels"] = py::make_tuple("apply_adjustments", "blend_layer");
    return d;
}

}  // namespace

PYBIND11_MODULE(_native, m) {
    m.doc() = "RasterGator native C++17 image kernels (adjustments + layer blending).";
    m.attr("__version__") = RG_NATIVE_VERSION;
    m.def("apply_adjustments", &apply_adjustments_impl, py::arg("img_bgr"), py::arg("adjustments"), py::arg("tone_lut"),
          "Apply the full adjustment pipeline to a BGR uint8 image using C++ threads. Returns a new BGR uint8 array.");
    m.def("blend_layer", &blend_layer_impl, py::arg("base"), py::arg("top"), py::arg("mask") = py::none(),
          py::arg("opacity") = 1.0, py::arg("mode") = std::string("normal"),
          "Blend top over base with an optional uint8 mask, opacity and one of the nine blend modes.");
    m.def("info", &native_info, "Build / thread information for the native module.");
}
