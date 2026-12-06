// xvf_core: native capture, localization and streaming keyword spotting for the dual-XVF3800 array.
//
// The C++ counterpart of the Python chain stream.py (ESP32 serial start + SPI receive + window assembly),
// localize.py (GCC-PHAT + SRP), tracking.py (activity gate + direction tracker) and the keyword trigger in
// speech_events.py. The arithmetic follows those files line by line so both chains agree; the differences are
// a shorter hop (default 1024 samples = 64 ms instead of 128 ms) and a *streaming* keyword spotter
// (sherpa-onnx C API) that fires as the word ends instead of waiting for silence and re-decoding the phrase.
//
// app.py starts this program when the pipeline is switched to "cpp" and relays its output to the WebSocket.
// Output: one JSON object per UDP datagram to 127.0.0.1:--udp (see native/README.md). Input: lines on stdin
// ("quit", "offset <samples>", "denoise 0|1", "multi 0|1", "calibrate", "fixed az,el;az,el|none").
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <complex>
#include <condition_variable>
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <fstream>
#include <map>
#include <mutex>
#include <numeric>
#include <optional>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include <arpa/inet.h>
#include <fcntl.h>
#include <linux/gpio.h>
#include <linux/spi/spidev.h>
#include <netinet/in.h>
#include <poll.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <termios.h>
#include <unistd.h>

#ifdef WITH_SHERPA
#include "third_party/c-api.h"
#endif
#ifdef WITH_VOSK
// the few functions of Vosk's C API (vosk_api.h) we use; the library ships in the Python wheel
extern "C" {
struct VoskModel; struct VoskRecognizer;
VoskModel *vosk_model_new(const char *model_path);
VoskRecognizer *vosk_recognizer_new(VoskModel *model, float sample_rate);
int vosk_recognizer_accept_waveform_f(VoskRecognizer *recognizer, const float *data, int length);
const char *vosk_recognizer_partial_result(VoskRecognizer *recognizer);
const char *vosk_recognizer_result(VoskRecognizer *recognizer);
const char *vosk_recognizer_final_result(VoskRecognizer *recognizer);
void vosk_set_log_level(int log_level);
}
#endif

using cplx = std::complex<double>;
static constexpr int RATE = 16000, WINDOW = 4096, FRAME = 512, OVERSAMPLE = 8, FFT_SIZE = FRAME * OVERSAMPLE;
static constexpr int SPI_FRAME_BYTES = 1280, NCH = 8, NPAIR = 28, NAZ = 120, NEL = 61, NDIR = NAZ * NEL;
static constexpr double SCORE_FLOOR = .24, FULL_SCALE = 2147483648.0;
static int HOP = 1024;                     // samples; --hop
// microphone sensitivity, 0 normal / 1 high / 2 max (stdin "sens N", --sens): lowers the voice-activity threshold,
// softens the keyword denoiser and lets the keyword AGC boost quiet (far) voices more
static std::atomic<int> g_sens{1};
static constexpr double SENS_ACTIVITY_DB[3] = {0, .5, 1.0}, SENS_OVER[3] = {1.6, 1.0, .6}, SENS_FLOOR[3] = {.04, .12, .25},
                        SENS_GAIN_MAX[3] = {300, 1000, 3000};
static int SLOT_WINDOW() { return 3 * WINDOW + 2; }
static int SLOT_HOP() { return 3 * HOP; }

static double now_s() {
  return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
}
static double wall_s() {
  return std::chrono::duration<double>(std::chrono::system_clock::now().time_since_epoch()).count();
}

// ------------------------------------------------------------------ output (UDP JSON to the Python relay)
static int g_sock = -1;
static sockaddr_in g_dest{};
static void emit(const std::string &json) {
  if (g_sock >= 0) sendto(g_sock, json.data(), json.size(), 0, (sockaddr *)&g_dest, sizeof g_dest);
  else { fwrite(json.data(), 1, json.size(), stdout); fputc('\n', stdout); fflush(stdout); }
}
static std::string esc(const std::string &s) {
  std::string o;
  for (char c : s) { if (c == '"' || c == '\\') o += '\\'; if ((unsigned char)c >= 0x20) o += c; }
  return o;
}
static void logmsg(const char *fmt, ...) {
  char buf[512]; va_list ap; va_start(ap, fmt); vsnprintf(buf, sizeof buf, fmt, ap); va_end(ap);
  emit(std::string("{\"t\":\"log\",\"msg\":\"") + esc(buf) + "\"}");
  fprintf(stderr, "xvf_core: %s\n", buf);
}
static std::string num(double v, int prec = 3) {
  if (!std::isfinite(v)) return "null";
  char b[48]; snprintf(b, sizeof b, "%.*f", prec, v); return b;
}

// ------------------------------------------------------------------ CRC32 (zlib polynomial), SPI frame
static uint32_t crc_table[256];
static void crc_init() {
  for (uint32_t i = 0; i < 256; i++) { uint32_t c = i; for (int k = 0; k < 8; k++) c = c & 1 ? 0xEDB88320u ^ (c >> 1) : c >> 1; crc_table[i] = c; }
}
static uint32_t crc32_update(uint32_t crc, const uint8_t *p, size_t n) {
  crc = ~crc; while (n--) crc = crc_table[(crc ^ *p++) & 0xff] ^ (crc >> 8); return ~crc;
}
template <class T> static T rd(const uint8_t *p) { T v; memcpy(&v, p, sizeof v); return v; }

struct Record { int board; uint64_t start; int count; uint32_t seq; uint64_t delivered; uint32_t overflows; std::vector<int32_t> block; };

// HEADER = struct.Struct("<4sIQHHQI"): magic, sequence, start, count, size, delivered, overflows (32 bytes)
static constexpr int HDR = 4 + 4 + 8 + 2 + 2 + 8 + 4;

static bool packet_fields(const uint8_t *p, size_t n, Record &r) {
  if (n < HDR) return false;
  bool x1 = !memcmp(p, "XVF1", 4), x2 = !memcmp(p, "XVF2", 4);
  if (!x1 && !x2) return false;
  r.board = x2; r.seq = rd<uint32_t>(p + 4); r.start = rd<uint64_t>(p + 8); r.count = rd<uint16_t>(p + 16);
  uint16_t size = rd<uint16_t>(p + 18); r.delivered = rd<uint64_t>(p + 20); r.overflows = rd<uint32_t>(p + 28);
  const uint8_t *data = p + HDR; size_t len = n - HDR;
  if (r.count < 1 || r.count > 128 || len != (size_t)(size & 0x7fff)) return false;
  r.block.assign(r.count * 2, 0);
  if (size & 0x8000) {                       // zigzag varints
    size_t w = 0; uint32_t word = 0; int shift = 0;
    for (size_t i = 0; i < len; i++) {
      uint8_t b = data[i];
      if (shift == 28 && b > 15) return false;
      word |= (uint32_t)(b & 127) << shift;
      if (b & 128) shift += 7;
      else { if (w >= r.block.size()) return false; r.block[w++] = (int32_t)((word >> 1) ^ (uint32_t)-(int32_t)(word & 1)); word = 0; shift = 0; }
    }
    if (shift || w != r.block.size()) return false;
  } else {
    if (len != (size_t)r.count * 8) return false;
    memcpy(r.block.data(), data, len);
  }
  return true;
}

static bool datagram_records(const uint8_t *d, size_t n, std::vector<Record> &out) {
  out.clear();
  if (n < 4 || memcmp(d, "X16B", 4)) { Record r; if (!packet_fields(d, n, r)) return false; out.push_back(std::move(r)); return true; }
  size_t pos = 4;
  while (pos < n) {
    if (out.size() == 3 || n - pos < HDR + 2) return false;
    const uint8_t *p = d + pos;
    bool x1 = !memcmp(p, "XVF1", 4), x2 = !memcmp(p, "XVF2", 4);
    Record r; r.board = x2; r.seq = rd<uint32_t>(p + 4); r.start = rd<uint64_t>(p + 8); r.count = rd<uint16_t>(p + 16);
    uint16_t size = rd<uint16_t>(p + 18); r.delivered = rd<uint64_t>(p + 20); r.overflows = rd<uint32_t>(p + 28);
    pos += HDR;
    int first = d[pos], shift = d[pos + 1];
    if ((!x1 && !x2) || r.count < 3 || r.count > 128 || first > 2 || shift > 16) return false;
    int extra = (r.count + 2 - first) / 3;
    if (size != 2 + 2 * (r.count + extra) || pos + size > n) return false;
    std::vector<int32_t> values(r.count + extra);
    for (int i = 0; i < r.count + extra; i++) values[i] = (int32_t)rd<int16_t>(d + pos + 2 + 2 * i) * (1 << shift);
    r.block.assign(r.count * 2, 1);
    for (int i = 0; i < r.count; i++) {
      int left = i + (i + 2 - first) / 3;     // Python floor division; operands are >= 0 here
      int marked = (i % 3) != first;
      r.block[2 * i] = (values[left] & -2) | marked;
      if (i % 3 == first) r.block[2 * i + 1] = values[left + 1] & -2;
    }
    out.push_back(std::move(r));
    pos += size;
  }
  return !out.empty();
}

// ------------------------------------------------------------------ window assembly (stream.CommonWindows)
struct Window { std::vector<int32_t> audio; double phase; long long origin; double arrival; };

static bool unpack_board(const std::vector<int32_t> &win, int col, std::vector<int32_t> &out, int &startOut) {
  // win: SLOT_WINDOW rows x 4 columns [a0 a1 b0 b1]; take columns col, col+1 as the stereo pair.
  auto at = [&](int row, int c) { return win[row * 4 + col + c]; };
  for (int start = 0; start < 3; start++) {
    bool ok = true;
    for (int i = 0; i < WINDOW && ok; i++) {
      int r = start + 3 * i;
      // marks of slot 0 are 0, of slots 1 and 2 are 1 (both columns); slots 1,2 column 1 hold exactly 1
      if ((at(r, 0) & 1) || (at(r, 1) & 1) || !(at(r + 1, 0) & 1) || !(at(r + 2, 0) & 1)) ok = false;
      else if (at(r + 1, 1) != 1 || at(r + 2, 1) != 1) ok = false;
    }
    if (!ok) continue;
    out.resize(WINDOW * 4);
    for (int i = 0; i < WINDOW; i++) {
      int r = start + 3 * i;
      out[i * 4 + 0] = at(r, 0) & -2; out[i * 4 + 1] = at(r + 1, 0) & -2;
      out[i * 4 + 2] = at(r + 2, 0) & -2; out[i * 4 + 3] = at(r, 1) & -2;
    }
    startOut = start;
    return true;
  }
  return false;
}

struct CommonWindows {
  std::map<uint64_t, Record> pending[2];
  std::deque<uint64_t> order[2];
  std::deque<std::vector<int32_t>> chunks;     // rows x 4
  long long total = 0;
  bool hasPrev = false; uint64_t prevStart = 0; int prevCount = 0; uint32_t prevSeq[2]{}; uint32_t prevOvf[2]{};
  long long gaps = 0, format_skips = 0;

  // returns true and fills w when a window is complete; overflow set when the ESP32 overflow counters moved
  bool add(const Record &packet, double arrival, Window &w, bool &overflow) {
    overflow = false;
    int board = packet.board;
    if (hasPrev && packet.start < prevStart + prevCount) return false;
    auto it = pending[1 - board].find(packet.start);
    if (it == pending[1 - board].end()) {
      auto &pd = pending[board];
      if (!pd.count(packet.start)) order[board].push_back(packet.start);
      pd[packet.start] = packet;
      while (pd.size() > 96) { pd.erase(order[board].front()); order[board].pop_front(); }
      return false;
    }
    Record other = std::move(it->second); pending[1 - board].erase(it);
    if (other.count != packet.count || std::llabs((long long)other.delivered - (long long)packet.delivered) > 2400) return false;
    const Record &a = board == 0 ? packet : other, &b = board == 0 ? other : packet;
    uint32_t seq[2] = {a.seq, b.seq}, ovf[2] = {a.overflows, b.overflows};
    overflow = hasPrev && (ovf[0] != prevOvf[0] || ovf[1] != prevOvf[1]);
    if (hasPrev) {
      if (packet.start != prevStart + prevCount || overflow || seq[0] != prevSeq[0] + 1 || seq[1] != prevSeq[1] + 1) {
        gaps++; chunks.clear(); total = 0;
      }
    }
    hasPrev = true; prevStart = packet.start; prevCount = packet.count;
    prevSeq[0] = seq[0]; prevSeq[1] = seq[1]; prevOvf[0] = ovf[0]; prevOvf[1] = ovf[1];
    std::vector<int32_t> rows(packet.count * 4);
    for (int i = 0; i < packet.count; i++) {
      rows[i * 4 + 0] = a.block[2 * i]; rows[i * 4 + 1] = a.block[2 * i + 1];
      rows[i * 4 + 2] = b.block[2 * i]; rows[i * 4 + 3] = b.block[2 * i + 1];
    }
    chunks.push_back(std::move(rows));
    total += packet.count;
    if (total < SLOT_WINDOW()) return false;
    long long origin = ((long long)packet.start + packet.count - total) / 3;
    std::vector<int32_t> win(SLOT_WINDOW() * 4);
    long long filled = 0;
    for (auto &c : chunks) {
      long long take = std::min<long long>((long long)c.size() / 4, SLOT_WINDOW() - filled);
      memcpy(win.data() + filled * 4, c.data(), take * 4 * sizeof(int32_t));
      filled += take; if (filled >= SLOT_WINDOW()) break;
    }
    long long remaining = SLOT_HOP();
    while (!chunks.empty() && (long long)chunks.front().size() / 4 <= remaining) { remaining -= chunks.front().size() / 4; chunks.pop_front(); }
    if (remaining && !chunks.empty()) chunks.front().erase(chunks.front().begin(), chunks.front().begin() + remaining * 4);
    total -= SLOT_HOP();
    std::vector<int32_t> A, B; int sa, sb;
    if (!unpack_board(win, 0, A, sa) || !unpack_board(win, 2, B, sb)) { format_skips++; return false; }
    w.audio.resize(WINDOW * NCH);
    for (int i = 0; i < WINDOW; i++) for (int c = 0; c < 4; c++) { w.audio[i * NCH + c] = A[i * 4 + c]; w.audio[i * NCH + 4 + c] = B[i * 4 + c]; }
    w.phase = (sb - sa) / 3.0; w.origin = origin; w.arrival = arrival;
    return true;
  }
};

// ------------------------------------------------------------------ FFT (iterative radix-2, cached twiddles)
struct FftPlan {
  size_t n; std::vector<size_t> rev; std::vector<cplx> tw;     // tw[k] = exp(-2 pi i k / n), k < n/2
  explicit FftPlan(size_t n_) : n(n_), rev(n_), tw(n_ / 2) {
    int bits = 0; while ((size_t)1 << bits < n) bits++;
    for (size_t i = 0; i < n; i++) { size_t r = 0; for (int b = 0; b < bits; b++) if (i >> b & 1) r |= (size_t)1 << (bits - 1 - b); rev[i] = r; }
    for (size_t k = 0; k < n / 2; k++) tw[k] = std::polar(1.0, -2 * M_PI * k / n);
  }
};
static const FftPlan &plan_for(size_t n) {
  static std::map<size_t, FftPlan> plans; auto it = plans.find(n);
  if (it == plans.end()) it = plans.emplace(n, FftPlan(n)).first;
  return it->second;
}
static void fft(std::vector<cplx> &a, bool inverse) {
  const FftPlan &p = plan_for(a.size()); size_t n = a.size();
  for (size_t i = 0; i < n; i++) if (i < p.rev[i]) std::swap(a[i], a[p.rev[i]]);
  for (size_t len = 2; len <= n; len <<= 1) {
    size_t half = len / 2, step = n / len;
    for (size_t i = 0; i < n; i += len)
      for (size_t j = 0; j < half; j++) {
        cplx w = inverse ? std::conj(p.tw[j * step]) : p.tw[j * step];
        cplx u = a[i + j], v = a[i + j + half] * w; a[i + j] = u + v; a[i + j + half] = u - v;
      }
  }
  if (inverse) { double s = 1.0 / n; for (auto &x : a) x *= s; }
}

// ------------------------------------------------------------------ minimal JSON number reading for config files
static std::string slurp(const std::string &path) { std::ifstream f(path); std::stringstream s; s << f.rdbuf(); return s.str(); }
static double json_num(const std::string &s, const std::string &key, double fallback) {
  auto k = s.find("\"" + key + "\""); if (k == std::string::npos) return fallback;
  auto c = s.find(':', k); if (c == std::string::npos) return fallback;
  return strtod(s.c_str() + c + 1, nullptr);
}
static std::vector<int> json_ints(const std::string &s, const std::string &key) {
  std::vector<int> v; auto k = s.find("\"" + key + "\""); if (k == std::string::npos) return v;
  auto a = s.find('[', k), b = s.find(']', a); std::stringstream ss(s.substr(a + 1, b - a - 1)); std::string t;
  while (std::getline(ss, t, ',')) v.push_back(atoi(t.c_str()));
  return v;
}

// ------------------------------------------------------------------ localizer (localize.Localizer)
struct Estimate {
  bool hasAz = false, hasEl = false; double az = 0, el = 0, score = 0;
  struct Cand { bool hasAz, hasEl; double az, el, score; };
  std::vector<Cand> candidates;
  bool usable() const { return hasAz || hasEl; }
};

struct Localizer {
  double pos[NCH][3]{};
  int pi[NPAIR], pj[NPAIR]; bool cross[NPAIR];
  double azg[NDIR], elg[NDIR], dirs[NDIR][3];
  std::vector<double> delays;                 // NPAIR x NDIR
  std::vector<int> band; double taper[FRAME];
  int kband0 = 0, kband1 = 0;

  explicit Localizer(const std::string &path) {
    std::string s = slurp(path);
    double gap = json_num(s, "board_gap_cm", 6), side = json_num(s, "mic_square_side_mm", 66.6), rot = json_num(s, "lower_clockwise_rotation_deg", 0);
    const char *names[2] = {"upper_clockwise_channels", "lower_clockwise_channels"};
    for (int b = 0; b < 2; b++) {
      auto order = json_ints(s, names[b]);
      if (order.size() != 4) { fprintf(stderr, "bad %s in %s\n", names[b], path.c_str()); exit(2); }
      for (int k = 0; k < 4; k++) {
        double ang = (45 + 90 * k + (b ? rot : 0)) * M_PI / 180, r = side / (1000 * sqrt(2.0));
        int ch = 4 * b + order[k];
        pos[ch][0] = cos(ang) * r; pos[ch][1] = sin(ang) * r;
      }
      for (int c = 0; c < 4; c++) pos[4 * b + c][2] = (1 - 2 * b) * gap / 200;
    }
    int p = 0;
    for (int i = 0; i < NCH; i++) for (int j = i + 1; j < NCH; j++) { pi[p] = i; pj[p] = j; cross[p] = i < 4 && j >= 4; p++; }
    for (int e = 0; e < NEL; e++) for (int a = 0; a < NAZ; a++) {
      int d = e * NAZ + a; azg[d] = 3.0 * a; elg[d] = -90 + 3.0 * e;
      double az = azg[d] * M_PI / 180, el = elg[d] * M_PI / 180;
      dirs[d][0] = cos(el) * cos(az); dirs[d][1] = cos(el) * sin(az); dirs[d][2] = sin(el);
    }
    delays.resize(NPAIR * NDIR);
    for (int q = 0; q < NPAIR; q++) for (int d = 0; d < NDIR; d++) {
      double dot = 0; for (int k = 0; k < 3; k++) dot += (pos[pi[q]][k] - pos[pj[q]][k]) * dirs[d][k];
      delays[q * NDIR + d] = dot * (RATE / 343.0);
    }
    for (int k = 0; k <= FRAME / 2; k++) { double f = k * (double)RATE / FRAME; if (f >= 450 && f <= 3800) band.push_back(k); }
    kband0 = band.front(); kband1 = band.back();
    for (int n = 0; n < FRAME; n++) taper[n] = 0.5 - 0.5 * cos(2 * M_PI * n / (FRAME - 1));
  }

  // returns false when a channel is too quiet (corr unset); levels[2] and profile[NCH][257] always filled
  bool measure(const std::vector<int32_t> &audio, const std::vector<double> *noise, std::vector<double> &corr,
               double levels[2], std::vector<double> &profile) {
    const int NB = FRAME / 2 + 1, NF = (WINDOW - FRAME) / 256 + 1;
    static std::vector<cplx> spec; spec.assign((size_t)NCH * NF * NB, 0);
    static std::vector<double> power; power.assign((size_t)NCH * NF * NB, 0);
    std::vector<cplx> buf(FRAME);
    bool quiet = false;
    for (int c = 0; c < NCH; c++) {
      double s1 = 0, s2 = 0;
      for (int i = 0; i < WINDOW; i++) { double v = audio[i * NCH + c]; s1 += v; s2 += v * v; }
      double sd = sqrt(std::max(0.0, s2 / WINDOW - (s1 / WINDOW) * (s1 / WINDOW)));
      if (sd < 2000) quiet = true;
      for (int f = 0; f < NF; f++) {
        for (int n = 0; n < FRAME; n++) buf[n] = cplx(audio[(f * 256 + n) * NCH + c] * taper[n], 0);
        fft(buf, false);
        for (int k = 0; k < NB; k++) { size_t idx = ((size_t)c * NF + f) * NB + k; spec[idx] = buf[k]; power[idx] = std::norm(buf[k]); }
      }
    }
    double bp[NCH];
    profile.assign((size_t)NCH * NB, 0);
    std::vector<double> tmp(NF);
    for (int c = 0; c < NCH; c++) {
      double acc = 0;
      for (int f = 0; f < NF; f++) { double s = 0; for (int k : band) s += power[((size_t)c * NF + f) * NB + k]; acc += s; }
      bp[c] = acc / NF;
      for (int k = 0; k < NB; k++) {
        for (int f = 0; f < NF; f++) tmp[f] = power[((size_t)c * NF + f) * NB + k];
        std::nth_element(tmp.begin(), tmp.begin() + NF / 2, tmp.end()); profile[(size_t)c * NB + k] = tmp[NF / 2];
      }
    }
    for (int b = 0; b < 2; b++) {
      double v[4] = {bp[4 * b], bp[4 * b + 1], bp[4 * b + 2], bp[4 * b + 3]}; std::sort(v, v + 4);
      levels[b] = 10 * log10(std::max((v[1] + v[2]) / 2, 1.0));
    }
    if (quiet) return false;
    corr.assign((size_t)NPAIR * FFT_SIZE, 0);
    std::vector<cplx> full(FFT_SIZE), cross_k(NB), weighted_k(NB);
    std::vector<double> excess;
    if (noise) {
      excess.resize((size_t)NCH * NF * NB);
      for (int c = 0; c < NCH; c++) for (int f = 0; f < NF; f++) for (int k = 0; k < NB; k++) {
        size_t idx = ((size_t)c * NF + f) * NB + k;
        excess[idx] = std::max(0.0, 1.0 - 1.35 * (*noise)[(size_t)c * NB + k] / std::max(power[idx], 1.0));
      }
    }
    const double scale = FFT_SIZE / (2.0 * band.size());
    for (int q = 0; q < NPAIR; q++) {
      int i = pi[q], j = pj[q];
      double support = 0;
      for (int k = 0; k < NB; k++) { cross_k[k] = 0; weighted_k[k] = 0; }
      for (int f = 0; f < NF; f++) for (int k = 0; k < NB; k++) {
        size_t ii = ((size_t)i * NF + f) * NB + k, jj = ((size_t)j * NF + f) * NB + k;
        cplx cr = std::conj(spec[ii]) * spec[jj];
        cplx ph = cr / std::max(std::abs(cr), 1e-12);
        cross_k[k] += ph;
        if (noise) { double w = sqrt(excess[ii] * excess[jj]); weighted_k[k] += ph * w; if (k >= kband0 && k <= kband1) support += w; }
      }
      for (int k = 0; k < NB; k++) cross_k[k] /= (double)NF;
      if (noise) {
        support = std::max(support / (NF * (double)band.size()), .42);
        for (int k = 0; k < NB; k++) cross_k[k] = .20 * cross_k[k] + .80 * (weighted_k[k] / (double)NF) / support;
      }
      for (int k = 0; k < NB; k++) if (k < kband0 || k > kband1) cross_k[k] = 0;
      std::fill(full.begin(), full.end(), cplx(0));
      full[0] = cplx(cross_k[0].real(), 0);
      for (int k = 1; k < NB; k++) { full[k] = cross_k[k]; full[FFT_SIZE - k] = std::conj(cross_k[k]); }
      fft(full, true);
      double *row = &corr[(size_t)q * FFT_SIZE];
      for (int t = 0; t < FFT_SIZE; t++) row[t] = full[(t + FFT_SIZE / 2) % FFT_SIZE].real() * scale;   // fftshift
    }
    return true;
  }

  // localize.reference_offset: with the source at the middle plane, vertically matched mics are equidistant, so
  // their GCC peak is the boards' relative delay. Returns the window's vote, or nullopt.
  std::optional<double> reference_offset(const std::vector<double> &corr, double phase) const {
    const int maximum = 14 * OVERSAMPLE, center = FFT_SIZE / 2, len = 2 * maximum + 1;
    std::vector<double> votes;
    for (int q = 0; q < NPAIR; q++) {
      if (!cross[q] || std::hypot(pos[pi[q]][0] - pos[pj[q]][0], pos[pi[q]][1] - pos[pj[q]][1]) >= .002) continue;
      const double *band = &corr[(size_t)q * FFT_SIZE + center - maximum];
      int peak = (int)(std::max_element(band, band + len) - band);
      if (!(0 < peak && peak < len - 1) || band[peak] < .32) continue;
      bool ambiguous = false;
      for (int t = 0; t < len; t++) if (std::abs(t - peak) >= 3 * OVERSAMPLE && band[t] > .88 * band[peak]) { ambiguous = true; break; }
      if (ambiguous) continue;
      double l = band[peak - 1], top = band[peak], r = band[peak + 1], curv = l - 2 * top + r;
      double frac = curv != 0 ? .5 * (l - r) / curv : 0;
      votes.push_back((peak + frac - maximum) / OVERSAMPLE + phase);
    }
    if (votes.size() < 3) return std::nullopt;
    std::vector<double> v = votes; std::sort(v.begin(), v.end());
    double mid = v.size() % 2 ? v[v.size() / 2] : .5 * (v[v.size() / 2 - 1] + v[v.size() / 2]);
    int near = 0; for (double x : votes) near += std::fabs(x - mid) <= .35;
    return near >= 3 ? std::optional<double>(mid) : std::nullopt;
  }

  Estimate direction(const std::vector<double> &corr, double phase, std::optional<double> offset) {
    // offset unset: the 12 in-board pairs only, upper hemisphere, azimuth only (uncalibrated)
    std::vector<int> idx;
    for (int d = 0; d < NDIR; d++) if (offset || elg[d] >= 0) idx.push_back(d);
    std::vector<double> scores(idx.size(), 0);
    int nsame = 0, ncross = 0;
    std::vector<double> sameAcc(idx.size(), 0), crossAcc(idx.size(), 0);
    for (int q = 0; q < NPAIR; q++) {
      if (!offset && cross[q]) continue;
      double corrn = (offset && cross[q]) ? (*offset - phase) : 0;
      const double *row = &corr[(size_t)q * FFT_SIZE];
      auto &acc = cross[q] ? crossAcc : sameAcc; (cross[q] ? ncross : nsame)++;
      for (size_t n = 0; n < idx.size(); n++) {
        double lag = (delays[(size_t)q * NDIR + idx[n]] + corrn) * OVERSAMPLE + FFT_SIZE / 2;
        int fl = (int)lag; double fr = lag - fl;            // lags are positive: astype(int32) == floor
        acc[n] += (1 - fr) * row[fl] + fr * row[fl + 1];
      }
    }
    for (size_t n = 0; n < idx.size(); n++)
      scores[n] = offset ? .5 * sameAcc[n] / nsame + .5 * crossAcc[n] / ncross : sameAcc[n] / nsame;
    size_t win = std::max_element(scores.begin(), scores.end()) - scores.begin();
    Estimate e; e.score = round(scores[win] * 1000) / 1000;
    if (scores[win] < SCORE_FLOOR) return e;
    // candidates (Localizer._extract_candidates)
    {
      std::vector<double> work = scores; double cosSep = cos(28 * M_PI / 180);
      for (int c = 0; c < 4; c++) {
        size_t pk = std::max_element(work.begin(), work.end()) - work.begin();
        double ps = work[pk];
        if (!std::isfinite(ps) || ps < .75 * SCORE_FLOOR) break;
        double el = elg[idx[pk]];
        e.candidates.push_back({std::fabs(el) < 90, (bool)offset, azg[idx[pk]], el, round(ps * 1000) / 1000});
        for (size_t n = 0; n < idx.size(); n++) {
          bool kill;
          if (!offset) { double sep = std::fabs(fmod(azg[idx[n]] - azg[idx[pk]] + 540, 360) - 180); kill = sep < 28; }
          else { double s = 0; for (int k = 0; k < 3; k++) s += dirs[idx[n]][k] * dirs[idx[pk]][k]; kill = s >= cosSep; }
          if (kill) work[n] = -INFINITY;
        }
      }
    }
    double bestDistant = -INFINITY; bool any = false;
    for (size_t n = 0; n < idx.size(); n++) {
      bool distant;
      if (!offset) distant = std::fabs(fmod(azg[idx[n]] - azg[idx[win]] + 540, 360) - 180) >= 28;
      else { double s = 0; for (int k = 0; k < 3; k++) s += dirs[idx[n]][k] * dirs[idx[win]][k]; distant = s < cos(28 * M_PI / 180); }
      if (distant) { any = true; bestDistant = std::max(bestDistant, scores[n]); }
    }
    if (any && scores[win] - bestDistant < .018) return e;
    double el = elg[idx[win]];
    if (std::fabs(el) < 90) { e.hasAz = true; e.az = azg[idx[win]]; }
    if (offset) { e.hasEl = true; e.el = el; }
    return e;
  }
};

// ------------------------------------------------------------------ tracking.py
static void unit_vector(const Estimate &e, double v[3]) {
  double az = (e.hasAz ? e.az : 0) * M_PI / 180, el = (e.hasEl ? e.el : 0) * M_PI / 180;
  v[0] = cos(el) * cos(az); v[1] = cos(el) * sin(az); v[2] = sin(el);
}
struct SoundActivity {
  std::vector<std::array<double, 2>> start; bool hasFloor = false; double floor[2]{};
  const char *update(const double levels[2], bool learn, bool continuing, bool sensitive) {
    if (!hasFloor) {
      if (learn) {
        start.push_back({levels[0], levels[1]});
        if (start.size() >= 8) {
          for (int b = 0; b < 2; b++) {             // np.percentile(..., 30): linear interpolation
            std::vector<double> v; for (auto &s : start) v.push_back(s[b]); std::sort(v.begin(), v.end());
            double p = .30 * (v.size() - 1); size_t lo = (size_t)p; double fr = p - lo;
            floor[b] = v[lo] + (lo + 1 < v.size() ? fr * (v[lo + 1] - v[lo]) : 0);
          }
          hasFloor = true; start.clear();
        }
      }
      return "learning";
    }
    double rise[2] = {levels[0] - floor[0], levels[1] - floor[1]};
    double th = sensitive ? (continuing ? 2.25 : 3.0) : (continuing ? 3.0 : 4.5);
    th = std::max(.5, th - SENS_ACTIVITY_DB[g_sens]);   bool active = std::min(rise[0], rise[1]) >= th - 1 && (rise[0] + rise[1]) / 2 >= th;
    if (learn && !active) for (int b = 0; b < 2; b++) floor[b] += std::clamp(rise[b] * .05, -.8, .04);
    return active ? "active" : "quiet";
  }
};
struct DirectionTracker {
  static constexpr double expiry = .68;
  double agreement = cos(17 * M_PI / 180), switching = cos(29 * M_PI / 180);
  bool hasVec = false; double vec[3]{}; std::deque<std::optional<std::array<double, 3>>> cands; double last = -1e18;
  // returns true and fills out when a direction is shown
  bool update(const Estimate *e, double now, Estimate &out) {
    if (now - last >= expiry) hasVec = false;
    if (!e || !e->usable()) { cands.push_back(std::nullopt); if (cands.size() > 5) cands.pop_front(); return false; }
    double cur[3]; unit_vector(*e, cur);
    cands.push_back(std::array<double, 3>{cur[0], cur[1], cur[2]}); if (cands.size() > 5) cands.pop_front();
    double avg[3]{}; int n = 0;
    for (auto &c : cands) if (c && (*c)[0] * cur[0] + (*c)[1] * cur[1] + (*c)[2] * cur[2] >= agreement) { for (int k = 0; k < 3; k++) avg[k] += (*c)[k]; n++; }
    if (n < 3) return false;
    double nn = sqrt(avg[0] * avg[0] + avg[1] * avg[1] + avg[2] * avg[2]); for (auto &x : avg) x /= nn;
    if (!hasVec || vec[0] * avg[0] + vec[1] * avg[1] + vec[2] * avg[2] < switching) { memcpy(vec, avg, sizeof vec); hasVec = true; }
    else { for (int k = 0; k < 3; k++) vec[k] = .68 * vec[k] + .32 * avg[k]; double m = sqrt(vec[0] * vec[0] + vec[1] * vec[1] + vec[2] * vec[2]); for (auto &x : vec) x /= m; }
    last = now;
    double el = atan2(vec[2], hypot(vec[0], vec[1])) * 180 / M_PI;
    out = Estimate(); out.score = e->score;
    if (std::fabs(el) < 88) { out.hasAz = true; out.az = fmod(atan2(vec[1], vec[0]) * 180 / M_PI + 360, 360); }
    if (e->hasEl) { out.hasEl = true; out.el = el; }
    return true;
  }
};

// speech_events.stable_direction / phrase_estimate (the lenient keyword rules)
static std::optional<Estimate> stable_direction(const std::vector<Estimate> &est) {
  if (est.empty()) return std::nullopt;
  size_t n = est.size(); std::vector<std::array<double, 3>> v(n);
  for (size_t i = 0; i < n; i++) unit_vector(est[i], v[i].data());
  double cosA = cos(35 * M_PI / 180); std::vector<int> votes(n, 0);
  for (size_t i = 0; i < n; i++) for (size_t j = 0; j < n; j++) if (v[i][0] * v[j][0] + v[i][1] * v[j][1] + v[i][2] * v[j][2] >= cosA) votes[i]++;
  size_t best = std::max_element(votes.begin(), votes.end()) - votes.begin();
  std::vector<bool> chosen(n, false);
  double need = n == 1 ? 1 : std::max(2.0, .5 * n);
  if (votes[best] >= need) { for (size_t j = 0; j < n; j++) chosen[j] = v[best][0] * v[j][0] + v[best][1] * v[j][1] + v[best][2] * v[j][2] >= cosA; }
  else { best = 0; for (size_t i = 1; i < n; i++) if (est[i].score > est[best].score) best = i; chosen[best] = true; }
  double m[3]{}; for (size_t j = 0; j < n; j++) if (chosen[j]) for (int k = 0; k < 3; k++) m[k] += v[j][k];
  double el = atan2(m[2], hypot(m[0], m[1])) * 180 / M_PI;
  Estimate o; o.score = est[best].score;
  if (std::fabs(el) < 88) { o.hasAz = true; o.az = fmod(atan2(m[1], m[0]) * 180 / M_PI + 360, 360); }
  if (est[best].hasEl) { o.hasEl = true; o.el = el; }
  return o;
}
static std::optional<Estimate> phrase_estimate(const Estimate &e) {
  if (e.usable()) return e;
  if (e.candidates.empty()) return std::nullopt;
  auto &c = e.candidates[0]; Estimate o; o.hasAz = c.hasAz; o.az = c.az; o.hasEl = c.hasEl; o.el = c.el; o.score = c.score;
  return o.usable() ? std::optional<Estimate>(o) : std::nullopt;
}

static std::string cands_json(const Estimate &e) {
  std::string s = "[";
  for (size_t i = 0; i < e.candidates.size(); i++) {
    auto &c = e.candidates[i];
    s += (i ? "," : "") + std::string("{\"azimuth\":") + (c.hasAz ? num(c.az, 1) : "null") + ",\"elevation\":" + (c.hasEl ? num(c.el, 1) : "null") + ",\"score\":" + num(c.score) + "}";
  }
  return s + "]";
}
static std::string est_json(const Estimate &e, bool withCands) {
  std::string s = "{\"azimuth\":" + (e.hasAz ? num(e.az, 2) : "null") + ",\"elevation\":" + (e.hasEl ? num(e.el, 2) : "null") + ",\"score\":" + num(e.score);
  if (withCands) s += ",\"candidates\":" + cands_json(e);
  return s + "}";
}

// sound_events.pcm_levels: peak recent 16 ms RMS and typical quiet-block RMS, dBFS
static void pcm_levels(const std::vector<int32_t> &audio, double &peak, double &quiet) {
  const int NBK = WINDOW / 256; std::vector<double> lv(NBK);
  for (int b = 0; b < NBK; b++) {
    double e[NCH];
    for (int c = 0; c < NCH; c++) {
      double m = 0; for (int i = 0; i < 256; i++) m += audio[(b * 256 + i) * NCH + c]; m /= 256;
      double s = 0; for (int i = 0; i < 256; i++) { double d = audio[(b * 256 + i) * NCH + c] - m; s += d * d; } e[c] = s / 256;
    }
    std::sort(e, e + NCH); double med = (e[3] + e[4]) / 2;
    lv[b] = 10 * log10(std::max(med / (FULL_SCALE * FULL_SCALE), 1e-10));
  }
  peak = *std::max_element(lv.end() - 8, lv.end());
  std::vector<double> s = lv; std::sort(s.begin(), s.end());
  double p = .25 * (NBK - 1); size_t lo = (size_t)p; quiet = s[lo] + (p - lo) * (s[lo + 1] - s[lo]);
}

// ------------------------------------------------------------------ hardware: serial, GPIO, SPI
static int serial_open(const char *path) {
  int fd = open(path, O_RDWR | O_NOCTTY | O_NONBLOCK);
  if (fd < 0) return -1;
  termios t{}; tcgetattr(fd, &t); cfmakeraw(&t); cfsetispeed(&t, B115200); cfsetospeed(&t, B115200);
  t.c_cflag |= CLOCAL | CREAD; t.c_cflag &= ~HUPCL; tcsetattr(fd, TCSANOW, &t);
  int bits = TIOCM_DTR | TIOCM_RTS; ioctl(fd, TIOCMBIC, &bits);
  return fd;
}
static void set_rts(int fd, bool on) { int b = TIOCM_RTS; ioctl(fd, on ? TIOCMBIS : TIOCMBIC, &b); }
static std::string serial_cmd(int fd, const std::string &line, double secs) {
  std::string out = "\n" + line + "\n"; if (write(fd, out.data(), out.size()) < 0) {}
  std::string got; char buf[4096]; double end = now_s() + secs;
  while (now_s() < end) { ssize_t n = read(fd, buf, sizeof buf); if (n > 0) got.append(buf, n); else usleep(5000); }
  return got;
}
static bool prepare_esp(int fd, std::string &err) {
  set_rts(fd, true); usleep(150000); set_rts(fd, false); sleep(2);
  tcflush(fd, TCIFLUSH);
  std::string diag = serial_cmd(fd, "DIAG", 1.3);
  if (diag.find("Board 0 firmware 1.0.9") == std::string::npos || diag.find("Board 1 firmware 3.2.1") == std::string::npos) { err = "ESP32 did not report both board firmwares"; return false; }
  std::string ctl = serial_cmd(fd, "CONTROL", 2);
  for (int i = 0; i < 2; i++) if (ctl.find("CONTROL board " + std::to_string(i) + " result: ESP_OK") == std::string::npos) { err = "microphone routing failed"; return false; }
  std::string st = serial_cmd(fd, "START", 1.5), status = serial_cmd(fd, "STATUS", .5);
  if (st.find("START result: ESP_OK") == std::string::npos) { err = "I2S start failed"; return false; }
  int boards = 0; size_t p = 0;
  while ((p = status.find("frames=", p)) != std::string::npos) { if (atol(status.c_str() + p + 7) >= 10000) boards++; p += 7; }
  if (boards < 2) { err = "I2S is not receiving frames on both boards"; return false; }
  return true;
}

struct SpiReader {
  int spi = -1, line = -1; uint32_t speed;
  std::mutex m; std::condition_variable cv; std::deque<std::pair<double, std::vector<uint8_t>>> q;
  std::atomic<long long> drops{0}; std::atomic<bool> stop{false}; std::thread th; std::string err;

  bool open_dev(const char *spidev, const char *chip, int offset, uint32_t hz, std::string &e) {
    speed = hz;
    spi = open(spidev, O_RDWR); if (spi < 0) { e = std::string("cannot open ") + spidev; return false; }
    uint8_t mode = SPI_MODE_0, bits = 8;
    ioctl(spi, SPI_IOC_WR_MODE, &mode); ioctl(spi, SPI_IOC_WR_BITS_PER_WORD, &bits); ioctl(spi, SPI_IOC_WR_MAX_SPEED_HZ, &hz);
    int cfd = open(chip, O_RDONLY); if (cfd < 0) { e = std::string("cannot open ") + chip; return false; }
    gpioevent_request req{}; req.lineoffset = offset; req.handleflags = GPIOHANDLE_REQUEST_INPUT;
    req.eventflags = GPIOEVENT_REQUEST_RISING_EDGE; strcpy(req.consumer_label, "xvf-spi-cpp");
    if (ioctl(cfd, GPIO_GET_LINEEVENT_IOCTL, &req) < 0) { close(cfd); e = "cannot request the SPI handshake GPIO (busy?)"; return false; }
    close(cfd); line = req.fd; return true;
  }
  int value() { gpiohandle_data d{}; return ioctl(line, GPIOHANDLE_GET_LINE_VALUES_IOCTL, &d) < 0 ? -1 : d.values[0]; }
  bool wait_edge(int ms) {
    pollfd p{line, POLLIN, 0}; if (poll(&p, 1, ms) <= 0) return false;
    gpioevent_data ev; return read(line, &ev, sizeof ev) == (ssize_t)sizeof ev;
  }
  void drain() { while (wait_edge(0)) {} }
  void run() {
    std::vector<uint8_t> tx(SPI_FRAME_BYTES, 0);
    while (!stop) {
      if (value() != 1) { if (!wait_edge(50)) continue; } else drain();
      if (value() != 1) continue;
      std::vector<uint8_t> rx(SPI_FRAME_BYTES);
      spi_ioc_transfer t{}; t.tx_buf = (uintptr_t)tx.data(); t.rx_buf = (uintptr_t)rx.data(); t.len = SPI_FRAME_BYTES; t.speed_hz = speed; t.bits_per_word = 8;
      if (ioctl(spi, SPI_IOC_MESSAGE(1), &t) < 0) { err = "SPI transfer failed"; stop = true; cv.notify_all(); return; }
      double tnow = now_s();
      { std::lock_guard<std::mutex> g(m); if (q.size() >= 1024) drops++; else q.emplace_back(tnow, std::move(rx)); }
      cv.notify_one();
    }
  }
  void start() { th = std::thread([this] { run(); }); }
  bool pop(std::pair<double, std::vector<uint8_t>> &out, int ms) {
    std::unique_lock<std::mutex> g(m);
    if (!cv.wait_for(g, std::chrono::milliseconds(ms), [this] { return !q.empty() || stop; })) return false;
    if (q.empty()) return false;
    out = std::move(q.front()); q.pop_front(); return true;
  }
  ~SpiReader() { stop = true; if (th.joinable()) th.join(); if (line >= 0) close(line); if (spi >= 0) close(spi); }
};

// ------------------------------------------------------------------ keyword spotting (sherpa-onnx, streaming)
struct Kws {
#ifdef WITH_SHERPA
  const SherpaOnnxKeywordSpotter *spotter = nullptr; const SherpaOnnxOnlineStream *stream = nullptr;
#endif
  bool ok = false; std::string error;
  bool init(const std::string &dir, const std::string &keywords) {
#ifdef WITH_SHERPA
    static std::string enc, dec, joi, tok;
    const std::string suffix = "-epoch-12-avg-2-chunk-16-left-64.int8.onnx";
    enc = dir + "/encoder" + suffix; dec = dir + "/decoder" + suffix; joi = dir + "/joiner" + suffix; tok = dir + "/tokens.txt";
    SherpaOnnxKeywordSpotterConfig c; memset(&c, 0, sizeof c);
    c.feat_config.sample_rate = RATE; c.feat_config.feature_dim = 80;
    c.model_config.transducer.encoder = enc.c_str(); c.model_config.transducer.decoder = dec.c_str(); c.model_config.transducer.joiner = joi.c_str();
    c.model_config.tokens = tok.c_str(); c.model_config.num_threads = 1; c.model_config.provider = "cpu";
    c.max_active_paths = 4; c.num_trailing_blanks = 1; c.keywords_score = 1.0f; c.keywords_threshold = 0.25f;
    c.keywords_file = keywords.c_str();
    spotter = SherpaOnnxCreateKeywordSpotter(&c);
    if (!spotter) { error = "cannot create the keyword spotter"; return false; }
    stream = SherpaOnnxCreateKeywordStream(spotter);
    ok = stream != nullptr; if (!ok) error = "cannot create the keyword stream";
    return ok;
#else
    (void)dir; (void)keywords; error = "built without sherpa-onnx"; return false;
#endif
  }
  // feed mono samples in [-1, 1]; returns the keyword text when one was just spotted
  std::string feed(const std::vector<float> &x) {
#ifdef WITH_SHERPA
    if (!ok) return "";
    SherpaOnnxOnlineStreamAcceptWaveform(stream, RATE, x.data(), (int32_t)x.size());
    std::string hit;
    while (SherpaOnnxIsKeywordStreamReady(spotter, stream)) {
      SherpaOnnxDecodeKeywordStream(spotter, stream);
      const SherpaOnnxKeywordResult *r = SherpaOnnxGetKeywordResult(spotter, stream);
      if (r && r->keyword && r->keyword[0]) { hit = r->keyword; SherpaOnnxResetKeywordStream(spotter, stream); }
      if (r) SherpaOnnxDestroyKeywordResult(r);
    }
    return hit;
#else
    (void)x; return "";
#endif
  }
};

// Streaming Vosk recognition with the full vocabulary; a keyword fires as soon as it appears in the *partial*
// result. Measured on the Jetson: 28-206 ms after the word ends, versus 410-560 ms for the sherpa spotter,
// whose streaming chunk has to fill and see trailing blanks first. A full vocabulary (not a keyword-only
// grammar) keeps other speech from being forced onto the keyword.
struct VoskSpotter {
#ifdef WITH_VOSK
  VoskModel *model = nullptr; VoskRecognizer *rec = nullptr;
#endif
  std::vector<std::string> keywords; std::map<std::string, int> seen; bool ok = false; std::string error;
  std::string transcript;                      // finished utterances, only used by --multitest
  bool init(const std::string &dir, const std::vector<std::string> &kws) {
#ifdef WITH_VOSK
    vosk_set_log_level(-1);
    model = vosk_model_new(dir.c_str()); if (!model) { error = "cannot load the Vosk model"; return false; }
    return init_shared(*this, kws);
#else
    (void)dir; (void)kws; error = "built without Vosk"; return false;
#endif
  }
  // a second recognizer on the same loaded model (the model is the expensive part)
  bool init_shared(const VoskSpotter &owner, const std::vector<std::string> &kws) {
#ifdef WITH_VOSK
    model = owner.model; if (!model) { error = "no Vosk model"; return false; }
    rec = vosk_recognizer_new(model, RATE); ok = rec != nullptr; keywords = kws;
    if (!ok) error = "cannot create the Vosk recognizer";
    return ok;
#else
    (void)owner; (void)kws; error = "built without Vosk"; return false;
#endif
  }
  void finish() {
#ifdef WITH_VOSK
    if (ok) { auto t = field(vosk_recognizer_final_result(rec), "text"); if (!t.empty()) transcript += (transcript.empty() ? "" : " ") + t; }
#endif
  }
  static std::string field(const char *json, const char *key) {
    std::string s = json ? json : "", k = std::string("\"") + key + "\"";
    auto p = s.find(k); if (p == std::string::npos) return "";
    p = s.find('"', s.find(':', p) + 1); if (p == std::string::npos) return "";
    auto e = s.find('"', p + 1); return e == std::string::npos ? "" : s.substr(p + 1, e - p - 1);
  }
  std::map<std::string, int> count(const std::string &text) const {
    std::map<std::string, int> n; std::stringstream ss(text); std::string w;
    while (ss >> w) for (auto &k : keywords) if (w == k) n[k]++;
    return n;
  }
  // feed mono samples in [-1, 1]; returns each keyword that just got a new occurrence (two players can overlap)
  std::vector<std::string> feed(const std::vector<float> &x) {
    std::vector<std::string> fired;
#ifdef WITH_VOSK
    if (!ok) return fired;
    std::vector<float> pcm(x.size()); for (size_t i = 0; i < x.size(); i++) pcm[i] = x[i] * 32767.f;
    bool final = vosk_recognizer_accept_waveform_f(rec, pcm.data(), (int)pcm.size()) == 1;
    std::string text = final ? field(vosk_recognizer_result(rec), "text") : field(vosk_recognizer_partial_result(rec), "partial");
    if (final && !text.empty()) transcript += (transcript.empty() ? "" : " ") + text;
    for (auto &[k, n] : count(text)) if (n > seen[k]) fired.push_back(k);
    if (final) seen.clear();                           // an utterance's counts only grow until it is final
    else for (auto &[k, n] : count(text)) seen[k] = std::max(seen[k], n);
#else
    (void)x;
#endif
    return fired;
  }
};

// ------------------------------------------------------------------ multi-source: two talkers at the same time
// GCC-PHAT sums every frequency of a pair into one curve, so the louder talker hides the other one. Speech is
// sparse in time-frequency instead: in a 32 ms frame most bins belong to one talker. Each bin votes for the
// direction its whitened phases fit best; up to two histogram peaks become beams. Per bin, a regularized
// least-squares fit of both steering vectors separates the talkers (each output keeps its own direction and nulls
// the other), and each output feeds its own keyword recognizer. The array is ~9.4 cm wide, so below ~700 Hz the
// two steering vectors are nearly equal and the regularization leaves the mixture in both outputs.
struct MultiSource {
  static constexpr int F = 512, STEP = 256, NB = F / 2 + 1, NA = 72, NE = 6, ND = NA * NE, PAST = 40, MAXB = 4;
  static constexpr double VOTE_LO = 800, VOTE_HI = 4000, SEP_LO = 250, COHERENCE = .55;
  static constexpr double MATCH_DEG = 30, SEP_DEG = 35, HOLD_S = 1.2, DECAY_S = .5, BG_S = 10, MIN_PEAK = 100, SECOND = .25, RIDGE = .8;
  static constexpr double ABOVE_NOISE = 8, REPLACE = 2;
  int k0, k1, ks;
  double tau[ND][NCH], dirs[ND][3], azd[ND], eld[ND], win[F];
  std::vector<std::complex<float>> steer;                // ND x (k1 - k0 + 1) x NCH, e^{+j w tau}
  std::vector<std::vector<int>> near;                    // grid neighbours within 12 deg, for peak smoothing
  std::vector<double> hist, bg, noise, inbuf, pending;   // bg: slow copy of hist, cancels steady sources (fans)
  struct Beam { bool on = false; double seen = -1e9, az = 0, el = 0, u[3]{1, 0, 0}, votes = 0; };
  Beam beam[MAXB];                                       // blind search uses 0-1; registered directions up to MAXB
  std::vector<double> ola[MAXB];
  std::vector<std::array<double, 2>> fixedDirs;          // registered (azimuth, elevation): no search, beams stay put
  struct Past { std::vector<cplx> X; double corr; };
  std::deque<Past> past;
  std::vector<float> out[MAXB];
  long long frames = 0;

  explicit MultiSource(const Localizer &L) {
    k0 = (int)ceil(VOTE_LO * F / RATE); k1 = (int)floor(VOTE_HI * F / RATE); ks = (int)ceil(SEP_LO * F / RATE);
    for (int n = 0; n < F; n++) win[n] = sqrt(.5 - .5 * cos(2 * M_PI * n / F));   // sqrt periodic Hann: perfect OLA at 50%
    for (int e = 0; e < NE; e++) for (int a = 0; a < NA; a++) {
      int d = e * NA + a; azd[d] = 5.0 * a; eld[d] = -15 + 15.0 * e;
      double az = azd[d] * M_PI / 180, el = eld[d] * M_PI / 180;
      dirs[d][0] = cos(el) * cos(az); dirs[d][1] = cos(el) * sin(az); dirs[d][2] = sin(el);
      for (int c = 0; c < NCH; c++) tau[d][c] = -(L.pos[c][0] * dirs[d][0] + L.pos[c][1] * dirs[d][1] + L.pos[c][2] * dirs[d][2]) * RATE / 343.0;
    }
    int nk = k1 - k0 + 1; steer.resize((size_t)ND * nk * NCH);
    for (int d = 0; d < ND; d++) for (int k = k0; k <= k1; k++) for (int c = 0; c < NCH; c++)
      steer[((size_t)d * nk + (k - k0)) * NCH + c] = std::polar(1.f, (float)(2 * M_PI * k / F * tau[d][c]));
    near.resize(ND); double c12 = cos(12 * M_PI / 180);
    for (int d = 0; d < ND; d++) for (int e = 0; e < ND; e++) if (dot(dirs[d], dirs[e]) >= c12) near[d].push_back(e);
    set_positions(L);
    hist.assign(ND, 0); bg.assign(ND, 0); noise.assign(NB, -1); inbuf.assign((size_t)F * NCH, 0);
    for (auto &o : ola) o.assign(F, 0);
  }
  static double dot(const double *a, const double *b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
  static double az_gap(double a, double b) { return std::fabs(fmod(a - b + 540, 360) - 180); }
  void reset() {
    std::fill(hist.begin(), hist.end(), 0); std::fill(bg.begin(), bg.end(), 0); for (auto &b : beam) b.on = false; past.clear(); pending.clear();
    for (auto &o : ola) std::fill(o.begin(), o.end(), 0);
    apply_fixed();
  }
  // registered players: one beam per registered direction, always on; an empty list goes back to the blind search
  void set_fixed(const std::vector<std::array<double, 2>> &dirs) { fixedDirs.assign(dirs.begin(), dirs.begin() + std::min(dirs.size(), (size_t)MAXB)); reset(); }
  void apply_fixed() {
    for (size_t b = 0; b < fixedDirs.size(); b++) {
      double az = fixedDirs[b][0] * M_PI / 180, el = fixedDirs[b][1] * M_PI / 180, u[3] = {cos(el) * cos(az), cos(el) * sin(az), sin(el)};
      beam[b].on = true; set_beam((int)b, u, 0, 0);
    }
  }
  bool fixed() const { return !fixedDirs.empty(); }

  // interleaved int32 samples (n x NCH); corr = lower-board delay in samples (offset - phase, as in Localizer)
  void feed(const int32_t *x, size_t n, double corr, double now) {
    for (size_t i = 0; i < n * NCH; i++) pending.push_back(x[i] / FULL_SCALE);
    size_t used = 0;
    while (pending.size() - used >= (size_t)STEP * NCH) {
      std::memmove(inbuf.data(), inbuf.data() + STEP * NCH, sizeof(double) * (F - STEP) * NCH);
      std::memcpy(inbuf.data() + (F - STEP) * NCH, pending.data() + used, sizeof(double) * STEP * NCH);
      used += STEP * NCH;
      frame(corr, now);
    }
    pending.erase(pending.begin(), pending.begin() + used);
  }

  // steering vector with the lower-board correction: X_c = S e^{-j w (tau_c + corr_c)}
  void steering(const double *u, int k, double corr, cplx a[NCH]) const {
    double w = 2 * M_PI * k / F;
    for (int c = 0; c < NCH; c++) {
      double t = 0; for (int q = 0; q < 3; q++) t -= posu[c][q] * u[q];
      t = t * RATE / 343.0 + (c >= 4 ? corr : 0);
      a[c] = std::polar(1.0, -w * t);
    }
  }
  double posu[NCH][3];
  void set_positions(const Localizer &L) { for (int c = 0; c < NCH; c++) for (int q = 0; q < 3; q++) posu[c][q] = L.pos[c][q]; }

  void frame(double corr, double now) {
    std::vector<cplx> X((size_t)NCH * NB), buf(F);
    for (int c = 0; c < NCH; c++) {
      for (int t = 0; t < F; t++) buf[t] = cplx(inbuf[(size_t)t * NCH + c] * win[t], 0);
      fft(buf, false);
      for (int k = 0; k < NB; k++) X[(size_t)c * NB + k] = buf[k];
    }
    frames++;
    if (fixed()) { separate(X, corr, (1 << MAXB) - 1, ola, out); return; }     // registered: nothing to search
    // ---- votes: one direction per coherent, above-noise bin
    double decay = exp(-STEP / (DECAY_S * RATE)), bgDecay = exp(-STEP / (BG_S * RATE));
    for (auto &h : hist) h *= decay;
    for (auto &h : bg) h *= bgDecay;
    int nk = k1 - k0 + 1;
    for (int k = k0; k <= k1; k++) {
      double P = 0; for (int c = 0; c < NCH; c++) P += std::norm(X[(size_t)c * NB + k]);
      double &nf = noise[k];
      if (nf < 0) nf = P; else nf = P < nf ? .9 * nf + .1 * P : nf * 1.003;
      if (P < ABOVE_NOISE * nf || P <= 0) continue;
      std::complex<float> Y[NCH]; double w = 2 * M_PI * k / F;
      for (int c = 0; c < NCH; c++) {
        cplx v = X[(size_t)c * NB + k]; v /= std::max(std::abs(v), 1e-20);
        if (c >= 4) v *= std::polar(1.0, w * corr);
        Y[c] = std::complex<float>(v);
      }
      int best = 0; float bestv = -1;
      const std::complex<float> *st = &steer[(size_t)(k - k0) * NCH];
      for (int d = 0; d < ND; d++, st += (size_t)nk * NCH) {
        std::complex<float> acc = 0; for (int c = 0; c < NCH; c++) acc += Y[c] * st[c];
        float v = std::norm(acc); if (v > bestv) { bestv = v; best = d; }
      }
      if (bestv / (NCH * NCH) >= COHERENCE) { hist[best] += 1; bg[best] += DECAY_S / BG_S; }   // same steady-state mass
    }
    // ---- peaks -> beams
    if (frames % 2 == 0) update_beams(now);
    // ---- separate this frame
    past.push_back({X, corr}); if ((int)past.size() > PAST) past.pop_front();
    separate(X, corr, 0b11, ola, out);
  }

  // small dense complex solve (K <= MAXB), partial pivoting
  static void solve(cplx G[MAXB][MAXB], cplx b[MAXB], int K) {
    for (int i = 0; i < K; i++) {
      int p = i; for (int r = i + 1; r < K; r++) if (std::abs(G[r][i]) > std::abs(G[p][i])) p = r;
      if (p != i) { for (int c = 0; c < K; c++) std::swap(G[i][c], G[p][c]); std::swap(b[i], b[p]); }
      for (int r = i + 1; r < K; r++) {
        cplx f = G[r][i] / G[i][i];
        for (int c = i; c < K; c++) G[r][c] -= f * G[i][c];
        b[r] -= f * b[i];
      }
    }
    for (int i = K - 1; i >= 0; i--) { for (int c = i + 1; c < K; c++) b[i] -= G[i][c] * b[c]; b[i] /= G[i][i]; }
  }

  void peak_dir(int d, double u[3], double &votes) const {
    u[0] = u[1] = u[2] = 0; votes = 0;
    for (int e : near[d]) { for (int q = 0; q < 3; q++) u[q] += hist[e] * dirs[e][q]; votes += hist[e]; }
    double n = sqrt(dot(u, u)); if (n > 0) for (int q = 0; q < 3; q++) u[q] /= n; else std::copy(dirs[d], dirs[d] + 3, u);
  }

  void update_beams(double now) {
    std::vector<double> sm(ND);
    for (int d = 0; d < ND; d++) { double s = 0; for (int e : near[d]) s += hist[e] - bg[e]; sm[d] = s; }
    std::vector<std::pair<double, std::array<double, 3>>> peaks;
    for (int r = 0; r < 2; r++) {
      int pk = (int)(std::max_element(sm.begin(), sm.end()) - sm.begin());
      double floor = r == 0 ? MIN_PEAK : std::max(MIN_PEAK, SECOND * peaks[0].first);
      if (sm[pk] < floor) break;
      std::array<double, 3> u; double votes; peak_dir(pk, u.data(), votes);
      peaks.push_back({sm[pk], u});
      // the boards are stacked only 6 cm apart, so elevation is coarse: talkers are told apart by azimuth
      double paz = atan2(u[1], u[0]) * 180 / M_PI;
      for (int d = 0; d < ND; d++) if (az_gap(azd[d], paz) < SEP_DEG) sm[d] = -1;
    }
    bool taken[2] = {false, false}, matched[2] = {false, false};
    // keep each beam on its own talker: nearest peak within MATCH_DEG
    for (int b = 0; b < 2; b++) {
      if (!beam[b].on) continue;
      int bestp = -1; double bd = MATCH_DEG;
      for (int p = 0; p < (int)peaks.size(); p++) if (!taken[p]) { double a = az_gap(beam[b].az, atan2(peaks[p].second[1], peaks[p].second[0]) * 180 / M_PI); if (a < bd) { bd = a; bestp = p; } }
      if (bestp >= 0) { taken[bestp] = matched[b] = true; set_beam(b, peaks[bestp].second.data(), peaks[bestp].first, now); }
    }
    for (int p = 0; p < (int)peaks.size(); p++) {
      if (taken[p]) continue;
      int slot = !beam[0].on ? 0 : !beam[1].on ? 1 : -1;
      if (slot < 0) {
        // both beams busy: a much stronger new talker takes over the weaker beam instead of waiting for it to expire
        double sup[2]; for (int b = 0; b < 2; b++) sup[b] = support(beam[b].u);
        int weak = sup[1] < sup[0];
        if (!matched[weak] || peaks[p].first > REPLACE * std::max(sup[weak], 1.0)) slot = weak;
      }
      if (slot < 0) continue;
      beam[slot].on = true; matched[slot] = true; set_beam(slot, peaks[p].second.data(), peaks[p].first, now); taken[p] = true;
      replay(slot);
    }
    for (int b = 0; b < 2; b++) if (beam[b].on && !matched[b] && now - beam[b].seen > HOLD_S) beam[b].on = false;
    // two beams drifted onto one talker: keep the better supported one
    if (beam[0].on && beam[1].on && az_gap(beam[0].az, beam[1].az) < SEP_DEG) beam[support(beam[0].u) < support(beam[1].u) ? 0 : 1].on = false;
  }
  double support(const double *u) const {
    double s = 0, c12 = cos(12 * M_PI / 180);
    for (int d = 0; d < ND; d++) if (dot(dirs[d], u) >= c12) s += hist[d] - bg[d];
    return s;
  }
  void set_beam(int b, const double *u, double votes, double now) {
    Beam &B = beam[b]; std::copy(u, u + 3, B.u); B.seen = now; B.votes = votes;
    B.el = asin(std::clamp(u[2], -1.0, 1.0)) * 180 / M_PI; B.az = fmod(atan2(u[1], u[0]) * 180 / M_PI + 360, 360);
  }
  // a talker's first ~0.6 s happened before their beam existed: rebuild that stretch for the new beam
  void replay(int b) {
    std::vector<double> o[MAXB]; for (auto &x : o) x.assign(F, 0);
    std::vector<float> r[MAXB];
    // the newest frame is separated by frame() right after this, so leave it out
    for (size_t i = 0; i < past.size(); i++) separate(past[i].X, past[i].corr, 1 << b, o, r);
    out[b].insert(out[b].end(), r[b].begin(), r[b].end());
    ola[b] = o[b];
  }

  void separate(const std::vector<cplx> &X, double corr, int mask, std::vector<double> *o, std::vector<float> *dst) {
    // per bin: least-squares amplitudes of every active beam's steering vector (ridge-regularized); one active
    // beam is plain delay-and-sum
    std::vector<cplx> S[MAXB]; for (auto &x : S) x.assign(F, 0);
    int idx[MAXB], K = 0; for (int b = 0; b < MAXB; b++) if (beam[b].on) idx[K++] = b;
    cplx A[MAXB][NCH], G[MAXB][MAXB], bv[MAXB];
    for (int k = ks; k < NB - 1 && K; k++) {
      for (int i = 0; i < K; i++) steering(beam[idx[i]].u, k, corr, A[i]);
      for (int i = 0; i < K; i++) { bv[i] = 0; for (int c = 0; c < NCH; c++) bv[i] += std::conj(A[i][c]) * X[(size_t)c * NB + k]; }
      if (K == 1) { S[idx[0]][k] = bv[0] / (double)NCH; continue; }
      for (int i = 0; i < K; i++) for (int j = 0; j < K; j++) {
        cplx g = 0; for (int c = 0; c < NCH; c++) g += std::conj(A[i][c]) * A[j][c];
        G[i][j] = g + (i == j ? RIDGE : 0.0);
      }
      solve(G, bv, K);
      for (int i = 0; i < K; i++) S[idx[i]][k] = bv[i];
    }
    for (int b = 0; b < MAXB; b++) {
      if (!(mask >> b & 1)) continue;
      std::vector<cplx> &s = S[b];
      for (int k = 1; k < NB - 1; k++) s[F - k] = std::conj(s[k]);
      fft(s, true);
      std::vector<double> &acc = o[b];
      for (int t = 0; t < F; t++) acc[t] += s[t].real() * win[t];
      for (int t = 0; t < STEP; t++) dst[b].push_back((float)acc[t]);
      std::memmove(acc.data(), acc.data() + STEP, sizeof(double) * (F - STEP));
      std::fill(acc.begin() + (F - STEP), acc.end(), 0);
    }
  }

  std::string beams_json() const {
    std::string j = "[";
    for (int b = 0; b < (fixed() ? (int)fixedDirs.size() : 2); b++) {
      if (b) j += ",";
      j += "{\"on\":" + std::string(beam[b].on ? "true" : "false") + ",\"azimuth\":" + num(beam[b].az, 1) + ",\"elevation\":" + num(beam[b].el, 1) +
           ",\"votes\":" + num(beam[b].votes, 0) + ",\"registered\":" + (fixed() ? "true" : "false") + "}";
    }
    return j + "]";
  }
};

// speech_events.suppress_noise, streaming: 512-sample Hann frames every 256 samples; each bin keeps
// sqrt(clip(1 - over * noise / power, floor, 1)) of itself (Python: over 1.6, floor .04; softer at higher mic
// sensitivity so a far, quiet voice isn't suppressed with the background), overlap-added with the
// squared-window normalisation. Adds 256 samples (16 ms) of delay.
struct SpeechCleaner {
  static constexpr int F = FRAME, H = FRAME / 2, NB = FRAME / 2 + 1;
  double win[F], in[F]{}, ola[F]{}, wt[F]{};
  std::vector<double> pending;
  SpeechCleaner() { for (int n = 0; n < F; n++) win[n] = 0.5 - 0.5 * cos(2 * M_PI * n / (F - 1)); }
  void reset() { std::fill(in, in + F, 0); std::fill(ola, ola + F, 0); std::fill(wt, wt + F, 0); pending.clear(); }
  // x in raw sample units; profile = noise power per bin (same units and taper as Localizer::measure)
  std::vector<double> feed(const std::vector<double> &x, const std::vector<double> &profile) {
    pending.insert(pending.end(), x.begin(), x.end());
    std::vector<double> out; std::vector<cplx> buf(F);
    size_t used = 0;
    while (pending.size() - used >= (size_t)H) {
      std::memmove(in, in + H, sizeof(double) * (F - H));
      std::memcpy(in + F - H, pending.data() + used, sizeof(double) * H); used += H;
      for (int n = 0; n < F; n++) buf[n] = cplx(in[n] * win[n], 0);
      fft(buf, false);
      for (int k = 0; k < NB; k++) {
        double g = sqrt(std::clamp(1.0 - SENS_OVER[g_sens] * profile[k] / std::max(std::norm(buf[k]), 1.0), SENS_FLOOR[g_sens], 1.0));
        buf[k] *= g; if (k > 0 && k < F / 2) buf[F - k] = std::conj(buf[k]);
      }
      fft(buf, true);
      for (int n = 0; n < F; n++) { ola[n] += buf[n].real() * win[n]; wt[n] += win[n] * win[n]; }
      for (int n = 0; n < H; n++) out.push_back(ola[n] / std::max(wt[n], 1e-8));
      std::memmove(ola, ola + H, sizeof(double) * (F - H)); std::fill(ola + F - H, ola + F, 0);
      std::memmove(wt, wt + H, sizeof(double) * (F - H)); std::fill(wt + F - H, wt + F, 0);
    }
    pending.erase(pending.begin(), pending.begin() + used);
    return out;
  }
};

// one recognizer thread per separated output: two Vosk decoders plus localization don't fit one core's 64 ms hop
struct SpotWorker {
  struct Chunk { std::vector<float> pcm; Estimate dir; std::string beams; double arrival; double tw;
                 std::vector<std::pair<double, Estimate>> recent;            // mono: the phrase's windows instead of a beam
                 double rms = 0; };                                          // separated output before the AGC
  std::deque<std::pair<double, double>> levels;                              // (time, rms) of this output's recent chunks
  VoskSpotter sp; int beam = 0; bool mono = false; std::atomic<double> usedUntil{-1e9}; std::thread th; std::mutex m; std::condition_variable cv; std::deque<Chunk> q; bool stop = false;
  void push(Chunk &&c) {
    { std::lock_guard<std::mutex> g(m);
      q.push_back(std::move(c));
      size_t n = 0; for (auto &x : q) n += x.pcm.size();
      while (n > (size_t)RATE && q.size() > 1) { n -= q.front().pcm.size(); q.pop_front(); }   // never more than 1 s behind
    }
    cv.notify_one();
  }
  void start() { th = std::thread([this] { run(); }); }
  void finish() { if (th.joinable()) { { std::lock_guard<std::mutex> g(m); stop = true; } cv.notify_one(); th.join(); } }
  // one talker: the direction comes from the phrase's own windows (lenient speech_events rules)
  void run_mono(Chunk &c, double tk) {
    auto fired = sp.feed(c.pcm);
    if (fired.empty()) return;
    std::vector<Estimate> est5; double used = usedUntil;
    for (auto &r : c.recent) if (r.first > used) est5.push_back(r.second);
    auto d = stable_direction(est5);
    for (auto &kw : fired) {
      double kwMs = (now_s() - c.arrival) * 1000, decMs = (now_s() - tk) * 1000;
      emit("{\"t\":\"event\",\"event\":\"speech\",\"engine\":\"vosk\",\"keyword\":\"" + esc(kw) + "\",\"direction\":" +
           (d ? est_json(*d, false) : std::string("null")) + ",\"windows\":" + std::to_string(est5.size()) +
           ",\"lat\":{\"keyword_ms\":" + num(kwMs, 2) + ",\"decode_ms\":" + num(decMs, 2) + "}}");
    }
    usedUntil = c.tw;     // the next keyword (maybe the other player) gets its own windows, not this phrase's
  }
  void run() {
    for (;;) {
      Chunk c;
      { std::unique_lock<std::mutex> g(m); cv.wait(g, [&] { return stop || !q.empty(); }); if (stop) return; c = std::move(q.front()); q.pop_front(); }
      double tk = now_s();
      if (mono) { run_mono(c, tk); continue; }
      levels.emplace_back(c.tw, c.rms);
      while (!levels.empty() && c.tw - levels.front().first > .5) levels.pop_front();
      for (auto &kw : sp.feed(c.pcm)) {
        // no de-duplication here: a loud talker leaking into the other output is sorted out by the engine, which knows
        // the mode (Duel: same word = same player, cooldown; Bond: both players say the same word, compare loudness)
        double kwMs = (now_s() - c.arrival) * 1000, decMs = (now_s() - tk) * 1000;
        // the word's loudness (peak chunk RMS over the last 0.5 s): the force of this talker in the Bond vector sum
        double rms = 0; for (auto &l : levels) rms = std::max(rms, l.second);
        emit("{\"t\":\"event\",\"event\":\"speech\",\"engine\":\"vosk-multi\",\"beam\":" + std::to_string(beam) + ",\"rms\":" + num(rms, 6) + ",\"keyword\":\"" + esc(kw) +
             "\",\"direction\":" + est_json(c.dir, false) + ",\"beams\":" + c.beams +
             ",\"lat\":{\"keyword_ms\":" + num(kwMs, 2) + ",\"decode_ms\":" + num(decMs, 2) + "}}");
      }
    }
  }
};

// ------------------------------------------------------------------ main loop
struct Args {
  std::string spidev = "/dev/spidev0.0", chip = "/dev/gpiochip0", serial = "/dev/ttyUSB0", array = "config/array.json", kws, keywords;
  std::string engine = "vosk", voskModel; std::vector<std::string> words{"snake"};
  int line = 105, udp = 47811; uint32_t speed = 8000000; double kwsGainMax = 300; std::optional<double> offset; bool denoise = true; std::string selftest, multitest, fixed, cleantest; bool multi = false; int beamEvery = 8;
};

static void process_selftest(const Args &a) {
  // reads a raw little-endian int32 window (4096 x 8), prints GCC/SRP results for parity checks against Python
  Localizer L(a.array); std::vector<int32_t> audio(WINDOW * NCH);
  FILE *f = fopen(a.selftest.c_str(), "rb"); if (!f || fread(audio.data(), 4, audio.size(), f) != audio.size()) { fprintf(stderr, "bad selftest file\n"); exit(2); }
  fclose(f);
  std::vector<double> corr, profile; double lv[2];
  bool okc = L.measure(audio, nullptr, corr, lv, profile);             // warm-up: FFT plans, buffers
  double t0 = now_s(); for (int r = 0; r < 20; r++) okc = L.measure(audio, nullptr, corr, lv, profile);
  double t1 = now_s(); t0 = t1 - (t1 - t0) / 20;
  printf("{\"levels\":[%s,%s],\"corr_ok\":%s", num(lv[0], 4).c_str(), num(lv[1], 4).c_str(), okc ? "true" : "false");
  if (okc) {
    Estimate e1 = L.direction(corr, 0, std::nullopt); double t2 = now_s();
    Estimate e2 = L.direction(corr, 0, a.offset ? a.offset : std::optional<double>(0.0));
    printf(",\"uncal\":%s,\"cal\":%s,\"measure_ms\":%s,\"direction_ms\":%s", est_json(e1, true).c_str(), est_json(e2, true).c_str(),
           num((t1 - t0) * 1000, 2).c_str(), num((t2 - t1) * 1000, 2).c_str());
  }
  if (okc) { auto ref = L.reference_offset(corr, 0); printf(",\"ref\":%s", ref ? num(*ref, 4).c_str() : "null"); }
  printf("}\n");
}

static void process_multitest(const Args &a) {
  // raw little-endian int32, 8 interleaved channels: prints the beams over time and what each separated output
  // (and the plain four-mic average, for comparison) recognizes
  FILE *f = fopen(a.multitest.c_str(), "rb"); if (!f) { fprintf(stderr, "bad multitest file\n"); exit(2); }
  std::vector<int32_t> audio; int32_t buf[4096];
  for (size_t n; (n = fread(buf, 4, 4096, f)) > 0;) audio.insert(audio.end(), buf, buf + n);
  fclose(f);
  size_t ns = audio.size() / NCH; Localizer L(a.array); MultiSource ms(L);
  VoskSpotter mono, sep[MultiSource::MAXB];
  bool vk = !a.voskModel.empty() && mono.init(a.voskModel, a.words);
  for (auto &x : sep) vk = vk && x.init_shared(mono, a.words);
  if (!a.fixed.empty()) {        // --fixed "az,el;az,el": registered directions instead of the blind search
    std::vector<std::array<double, 2>> d; std::stringstream ss(a.fixed); std::string item;
    while (std::getline(ss, item, ';')) { double az, el; if (sscanf(item.c_str(), "%lf,%lf", &az, &el) == 2) d.push_back({az, el}); }
    ms.set_fixed(d);
  }
  double corr = a.offset.value_or(0), agc[MultiSource::MAXB + 1], procS = 0; int nh = 0;
  for (auto &g : agc) g = 1e-4;
  auto norm = [&](std::vector<float> &x, double &pk) {
    double m = 0; for (float v : x) m = std::max(m, (double)std::fabs(v));
    pk = std::max(m, pk * pow(.5, x.size() / (3.0 * RATE))); double g = std::min(.5 / std::max(pk, 1e-6), a.kwsGainMax);
    for (auto &v : x) v = (float)std::clamp(v * g, -1.0, 1.0);
  };
  for (size_t s0 = 0; s0 + HOP <= ns; s0 += HOP, nh++) {
    double t = (double)s0 / RATE, c0 = now_s();
    ms.feed(&audio[s0 * NCH], HOP, corr, t);
    procS += now_s() - c0;
    if (nh % a.beamEvery == 0) printf("t=%5.2f beams=%s\n", t, ms.beams_json().c_str());
    if (!vk) { for (auto &o : ms.out) o.clear(); continue; }
    std::vector<float> m(HOP);
    for (int i = 0; i < HOP; i++) { double v = 0; for (int c = 0; c < 4; c++) v += audio[(s0 + i) * NCH + c]; m[i] = (float)(v / (4 * FULL_SCALE)); }
    norm(m, agc[MultiSource::MAXB]);
    for (auto &k : mono.feed(m)) printf("t=%5.2f mono heard %s\n", t, k.c_str());
    for (int b = 0; b < MultiSource::MAXB; b++) {
      if (ms.out[b].empty()) continue;
      norm(ms.out[b], agc[b]);
      for (auto &k : sep[b].feed(ms.out[b])) printf("t=%5.2f beam%d heard %s at az %.0f el %.0f\n", t, b, k.c_str(), ms.beam[b].az, ms.beam[b].el);
      ms.out[b].clear();
    }
  }
  printf("separation %.2f ms per %d-sample hop\n", procS * 1000 / std::max(nh, 1), HOP);
  if (vk) {
    mono.finish(); printf("MONO : %s\n", mono.transcript.c_str());
    for (int b = 0; b < MultiSource::MAXB; b++) { sep[b].finish(); if (!sep[b].transcript.empty()) printf("BEAM%d: %s\n", b, sep[b].transcript.c_str()); }
  }
}

static void process_cleantest(const Args &a) {
  // one talker in noise (raw int32 x 8, the first second noise only): Vosk on the plain four-mic average vs the
  // keyword path's delay-and-sum + spectral suppression. --fixed "az,el" gives the talker's direction.
  FILE *f = fopen(a.cleantest.c_str(), "rb"); if (!f) { fprintf(stderr, "bad cleantest file\n"); exit(2); }
  std::vector<int32_t> audio; int32_t buf[4096];
  for (size_t n; (n = fread(buf, 4, 4096, f)) > 0;) audio.insert(audio.end(), buf, buf + n);
  fclose(f);
  size_t ns = audio.size() / NCH; Localizer L(a.array);
  std::vector<double> corr, profile, noise; double lv[2];
  std::vector<int32_t> win(audio.begin(), audio.begin() + (size_t)WINDOW * NCH);
  L.measure(win, nullptr, corr, lv, profile); noise = profile;                    // first 256 ms: background only
  double az = 0, el = 0; bool steer = sscanf(a.fixed.c_str(), "%lf,%lf", &az, &el) == 2;
  double delay[4] = {0, 0, 0, 0};
  if (steer) {
    double ar = az * M_PI / 180, er = el * M_PI / 180, u[3] = {cos(er) * cos(ar), cos(er) * sin(ar), sin(er)}, cen[3] = {0, 0, 0};
    for (int c = 0; c < 4; c++) for (int q = 0; q < 3; q++) cen[q] += L.pos[c][q] / 4;
    for (int c = 0; c < 4; c++) { double d = 0; for (int q = 0; q < 3; q++) d += (L.pos[c][q] - cen[q]) * u[q]; delay[c] = d * RATE / 343.0; }
  }
  VoskSpotter plain, clean;
  if (!(plain.init(a.voskModel, a.words) && clean.init_shared(plain, a.words))) { fprintf(stderr, "vosk\n"); exit(2); }
  SpeechCleaner cl; std::vector<double> prof(SpeechCleaner::NB);
  for (int k = 0; k < SpeechCleaner::NB; k++) { double m = 0; for (int c = 0; c < 4; c++) m += noise[(size_t)c * SpeechCleaner::NB + k]; prof[k] = m / 4 / 2; }
  double agc[2] = {1e-4, 1e-4};
  auto norm = [&](std::vector<float> &x, double &pk) {
    double m = 0; for (float v : x) m = std::max(m, (double)std::fabs(v));
    pk = std::max(m, pk * pow(.5, x.size() / (3.0 * RATE))); double g = std::min(.5 / std::max(pk, 1e-6), a.kwsGainMax);
    for (auto &v : x) v = (float)std::clamp(v * g, -1.0, 1.0);
  };
  for (size_t s0 = 4; s0 + HOP + 4 <= ns; s0 += HOP) {
    std::vector<float> p(HOP); std::vector<double> r(HOP);
    for (int i = 0; i < HOP; i++) {
      double v = 0, w = 0;
      for (int c = 0; c < 4; c++) {
        v += audio[(s0 + i) * NCH + c];
        double t = (double)(s0 + i) - delay[c]; size_t i0 = (size_t)floor(t); double fr = t - i0;
        w += (1 - fr) * audio[i0 * NCH + c] + fr * audio[(i0 + 1) * NCH + c];
      }
      p[i] = (float)(v / 4 / FULL_SCALE); r[i] = w / 4;
    }
    r = cl.feed(r, prof);
    std::vector<float> q(r.size()); for (size_t i = 0; i < r.size(); i++) q[i] = (float)(r[i] / FULL_SCALE);
    norm(p, agc[0]); norm(q, agc[1]);
    plain.feed(p); clean.feed(q);
  }
  plain.finish(); clean.finish();
  printf("PLAIN: %s\nCLEAN: %s\n", plain.transcript.c_str(), clean.transcript.c_str());
}

int main(int argc, char **argv) {
  Args a;
  for (int i = 1; i < argc; i++) {
    std::string k = argv[i]; auto v = [&] { return i + 1 < argc ? std::string(argv[++i]) : std::string(); };
    if (k == "--spi-device") a.spidev = v(); else if (k == "--gpiochip") a.chip = v(); else if (k == "--line") a.line = std::stoi(v());
    else if (k == "--serial") a.serial = v(); else if (k == "--array") a.array = v(); else if (k == "--udp") a.udp = std::stoi(v());
    else if (k == "--speed") a.speed = std::stoul(v()); else if (k == "--offset") a.offset = std::stod(v());
    else if (k == "--hop") HOP = std::stoi(v()); else if (k == "--kws-model") a.kws = v(); else if (k == "--keywords") a.keywords = v();
    else if (k == "--kws-gain-max") a.kwsGainMax = std::stod(v());
    else if (k == "--sens") g_sens = std::clamp(std::stoi(v()), 0, 2);
    else if (k == "--kws-engine") a.engine = v(); else if (k == "--vosk-model") a.voskModel = v();
    else if (k == "--words") { a.words.clear(); std::stringstream ss(v()); std::string w; while (std::getline(ss, w, ',')) a.words.push_back(w); }
    else if (k == "--no-denoise") a.denoise = false; else if (k == "--selftest") a.selftest = v();
    else if (k == "--multi") a.multi = true; else if (k == "--multitest") a.multitest = v(); else if (k == "--fixed") a.fixed = v(); else if (k == "--cleantest") a.cleantest = v(); else if (k == "--beam-every") a.beamEvery = std::max(1, std::stoi(v()));
    else { fprintf(stderr, "unknown argument %s\n", k.c_str()); return 2; }
  }
  if (HOP < 256 || HOP > WINDOW || WINDOW % HOP) { fprintf(stderr, "--hop must divide 4096 and be >= 256\n"); return 2; }
  crc_init();
  if (!a.selftest.empty()) { process_selftest(a); return 0; }
  if (!a.multitest.empty()) { process_multitest(a); return 0; }
  if (!a.cleantest.empty()) { process_cleantest(a); return 0; }
  g_sock = socket(AF_INET, SOCK_DGRAM, 0); g_dest.sin_family = AF_INET; g_dest.sin_port = htons(a.udp); g_dest.sin_addr.s_addr = htonl(INADDR_LOOPBACK);

  Localizer L(a.array);
  Kws kws; SpotWorker monoW; VoskSpotter &vosk = monoW.sp; bool kwsOk = false; std::string kwsWhat;
  if (a.engine == "vosk" && !a.voskModel.empty()) { kwsOk = vosk.init(a.voskModel, a.words); kwsWhat = kwsOk ? "Vosk partial results" : vosk.error; }
  else if (!a.kws.empty()) { kwsOk = kws.init(a.kws, a.keywords); kwsWhat = kwsOk ? "sherpa-onnx spotter" : kws.error; }
  else kwsWhat = "off";
  MultiSource ms(L); SpotWorker sep[MultiSource::MAXB]; bool sepOk = false;
  if (kwsOk && a.engine == "vosk") { sepOk = true; for (auto &wk : sep) sepOk = sepOk && wk.sp.init_shared(vosk, a.words); }
  logmsg("native pipeline: hop %d samples (%.0f ms), keyword: %s", HOP, HOP * 1000.0 / RATE, kwsWhat.c_str());

  emit("{\"t\":\"status\",\"status\":\"checking the ESP32 and both boards\"}");
  int sfd = serial_open(a.serial.c_str());
  if (sfd < 0) { emit("{\"t\":\"fatal\",\"error\":\"cannot open " + esc(a.serial) + "\"}"); return 1; }
  std::string err;
  if (!prepare_esp(sfd, err)) { emit("{\"t\":\"fatal\",\"error\":\"" + esc(err) + "\"}"); close(sfd); return 1; }
  SpiReader rdr;
  if (!rdr.open_dev(a.spidev.c_str(), a.chip.c_str(), a.line, a.speed, err)) { emit("{\"t\":\"fatal\",\"error\":\"" + esc(err) + "\"}"); close(sfd); return 1; }
  rdr.start();
  if (sepOk) for (int b = 0; b < MultiSource::MAXB; b++) { sep[b].beam = b; sep[b].start(); }   // after the early-exit paths
  if (kwsOk && a.engine == "vosk") { monoW.mono = true; monoW.start(); }
  { std::string m = "\nSPIAUDIO 16\n"; if (write(sfd, m.data(), m.size()) < 0) {} }
  emit("{\"t\":\"status\",\"status\":\"receiving SPI audio (native)\"}");

  // stdin commands
  std::atomic<bool> quit{false}; std::mutex cmdm; std::optional<double> offset = a.offset; bool denoise = a.denoise, multi = a.multi; double calibrateUntil = 0;
  std::vector<std::array<double, 2>> fixedReq; int fixedVer = 0, fixedApplied = 0;    // "fixed az,el;az,el" | "fixed none"
  std::thread stdin_th([&] {
    std::string ln; char c;
    while (!quit && read(0, &c, 1) == 1) {
      if (c != '\n') { ln += c; continue; }
      std::lock_guard<std::mutex> g(cmdm);
      if (ln == "quit") quit = true;
      else if (ln.rfind("offset ", 0) == 0) { std::string v = ln.substr(7); offset = v == "none" ? std::nullopt : std::optional<double>(atof(v.c_str())); }
      else if (ln.rfind("denoise ", 0) == 0) denoise = ln.substr(8) == "1";
      else if (ln.rfind("multi ", 0) == 0) multi = ln.substr(6) == "1";
      else if (ln.rfind("sens ", 0) == 0) g_sens = std::clamp(atoi(ln.c_str() + 5), 0, 2);
      else if (ln == "calibrate") calibrateUntil = now_s() + 5;          // the engine collects the votes
      else if (ln.rfind("fixed ", 0) == 0) {
        fixedReq.clear(); std::stringstream ss(ln.substr(6)); std::string item;
        while (std::getline(ss, item, ';')) { double az, el; if (sscanf(item.c_str(), "%lf,%lf", &az, &el) == 2) fixedReq.push_back({az, el}); }
        fixedVer++;
      }
      ln.clear();
    }
    quit = true;
  });
  stdin_th.detach();

  CommonWindows windows; SoundActivity activity; DirectionTracker tracker;
  std::vector<double> noiseSpec; bool hasNoise = false;
  double levelDb = NAN, floorDb = NAN, lastAudio = 0, lastDirection = -1e9;
  long long frames = 0, received = 0, missing = 0, crcErrors = 0, nwin = 0; long long wireBytes = 0, rateBytes = 0; double lastRate = now_s(), mbps = NAN;
  uint32_t prevSeq[2]{}; bool hasPrevSeq[2]{}; double lastPacket[2]{0, 0}, lastCounters = 0;
  std::deque<std::pair<double, Estimate>> recent;     // (time, estimate) of active windows, for the keyword direction
  long long fedUntil = -1;                              // last sample index already fed to the keyword spotter
  bool multiWas = false; double sepAgc[2] = {1e-4, 1e-4};
  SpeechCleaner cleaner; Estimate lastShown; double lastShownT = -1e9;   // keyword audio: steer + denoise (with --denoise)
  double agcPeak = 1e-4;
  std::vector<Record> recs; std::pair<double, std::vector<uint8_t>> item;
  std::vector<double> corr, profile;

  while (!quit) {
    if (rdr.stop) { emit("{\"t\":\"fatal\",\"error\":\"" + esc(rdr.err.empty() ? "SPI reader stopped" : rdr.err) + "\"}"); break; }
    bool got = rdr.pop(item, 100);
    double now = got ? item.first : now_s();
    if (got) {
      const uint8_t *f = item.second.data();
      // SPI_HEADER "<4sHHI": magic, payload length, SPI sequence, CRC32 over header[:8] + payload (12 bytes)
      uint16_t plen = rd<uint16_t>(f + 4); uint32_t want = rd<uint32_t>(f + 8);
      bool ok = !memcmp(f, "XS01", 4) && plen >= 1 && plen <= SPI_FRAME_BYTES - 12 &&
                crc32_update(crc32_update(0, f, 8), f + 12, plen) == want && datagram_records(f + 12, plen, recs);
      if (!ok) crcErrors++;
      else {
        wireBytes += SPI_FRAME_BYTES; frames++;
        for (auto &r : recs) {
          uint32_t delta = hasPrevSeq[r.board] ? r.seq - prevSeq[r.board] : 1;
          if (delta > 0 && delta < 0x80000000u) { missing += delta - 1; received++; prevSeq[r.board] = r.seq; hasPrevSeq[r.board] = true; }
          lastPacket[r.board] = now;
          Window w; bool overflow;
          if (!windows.add(r, now, w, overflow)) continue;
          // ---------------------------------------------------------- one window (app.Engine.on_window, solo)
          double t0 = now_s();
          std::optional<double> off; bool dn, mu; double calUntil;
          { std::lock_guard<std::mutex> g(cmdm); off = offset; dn = denoise; mu = multi; calUntil = calibrateUntil;
            if (fixedVer != fixedApplied) {
              fixedApplied = fixedVer; ms.set_fixed(fixedReq);
              logmsg("separation: %s", fixedReq.empty() ? "blind search (2 talkers)" : (std::to_string(fixedReq.size()) + " registered directions").c_str());
            } }
          bool calibrating = now_s() < calUntil;      // like app.py: no denoise, no noise learning while sampling
          // two-talker mode needs the cross-board calibration (steering vectors span both boards) and Vosk
          bool useMulti = mu && sepOk && off.has_value();
          if (useMulti != multiWas) { ms.reset(); multiWas = useMulti; logmsg("two-talker separation %s", useMulti ? "on" : "off"); }
          double lv[2];
          bool haveCorr = L.measure(w.audio, (dn && hasNoise && !calibrating) ? &noiseSpec : nullptr, corr, lv, profile);
          double peak, quietLv; pcm_levels(w.audio, peak, quietLv);
          double tw = now_s();
          if (std::isfinite(levelDb)) peak = std::max(peak, levelDb - 26 * (tw - lastAudio));
          levelDb = round(peak * 10) / 10;
          if (!std::isfinite(floorDb) || tw - lastAudio > 2) floorDb = quietLv;
          else floorDb += std::clamp(.12 * (quietLv - floorDb), -.9, .15);
          lastAudio = tw; nwin++;
          const char *src = activity.update(lv, !calibrating, tw - lastDirection < DirectionTracker::expiry, true);
          std::string source = src;
          if (calibrating && source == "active" && haveCorr && tw < calUntil - .45)
            if (auto vote = L.reference_offset(corr, w.phase)) emit("{\"t\":\"vote\",\"offset\":" + num(*vote, 4) + "}");
          if ((source == "learning" || source == "quiet") && !calibrating) {
            if (!hasNoise) { noiseSpec = profile; hasNoise = true; }
            else for (size_t k = 0; k < noiseSpec.size(); k++) noiseSpec[k] = .91 * noiseSpec[k] + .09 * profile[k];
          }
          Estimate est, shown; bool hasEst = false, hasShown = false;
          if (source != "active" || !haveCorr) { tracker.update(nullptr, tw, shown); if (source == "active") source = "uncertain"; }
          else {
            est = L.direction(corr, w.phase, off); hasEst = true;
            hasShown = tracker.update(&est, tw, shown);
            if (hasShown) { lastShown = shown; lastShownT = tw; }
            source = hasShown ? "tracking" : "uncertain";
            if (hasShown) lastDirection = tw;
            if (auto pe = phrase_estimate(est)) recent.emplace_back(tw, *pe);
          }
          while (!recent.empty() && tw - recent.front().first > 1.5) recent.pop_front();
          double procMs = (now_s() - t0) * 1000, ageMs = (now_s() - w.arrival) * 1000;
          std::string msg = "{\"t\":\"win\",\"source\":\"" + source + "\",\"level_dbfs\":" + num(levelDb, 1) + ",\"noise_floor_dbfs\":" + num(floorDb, 2) +
                            ",\"candidates\":" + (hasEst ? cands_json(est) : std::string("[]"));
          if (hasShown) msg += ",\"direction\":" + est_json(shown, false);
          if (useMulti) msg += ",\"beams\":" + ms.beams_json();
          msg += ",\"lat\":{\"proc_ms\":" + num(procMs, 2) + ",\"age_ms\":" + num(ageMs, 2) + ",\"hop_ms\":" + num(HOP * 1000.0 / RATE, 1) + ",\"window_ms\":" + num(WINDOW * 1000.0 / RATE, 1) + "}}";
          emit(msg);
          // ---------------------------------------------------------- streaming keyword spotting
          if (kwsOk) {
            // feed only samples the spotter hasn't seen; after a gap (or at the start) the newest hop
            long long end = w.origin + WINDOW;
            long long from = (fedUntil < w.origin || fedUntil > end) ? end - HOP : fedUntil;
            if (end > from && useMulti) {
              // two talkers: separate here, decode each output on its own thread; the beam gives the direction
              ms.feed(&w.audio[(size_t)(from - w.origin) * NCH], (size_t)(end - from), *off - w.phase, tw);
              fedUntil = end;
              std::string beams = ms.beams_json();
              for (int b = 0; b < MultiSource::MAXB; b++) {
                std::vector<float> &x = ms.out[b]; double pk = 0, ss = 0;
                if (x.empty()) continue;
                for (float v : x) { pk = std::max(pk, (double)std::fabs(v)); ss += (double)v * v; }
                double rawRms = sqrt(ss / x.size());
                sepAgc[b] = std::max(pk, sepAgc[b] * pow(.5, x.size() / (3.0 * RATE)));
                double gain = std::min(.5 / std::max(sepAgc[b], 1e-6), SENS_GAIN_MAX[g_sens]);
                for (auto &v : x) v = (float)std::clamp(v * gain, -1.0, 1.0);
                Estimate d; d.hasAz = d.hasEl = true; d.az = round(ms.beam[b].az * 10) / 10; d.el = round(ms.beam[b].el * 10) / 10;
                d.score = round(ms.beam[b].votes / (ms.beam[b].votes + 100) * 1000) / 1000;
                sep[b].push({std::move(x), d, beams, w.arrival, tw, {}, rawRms});
                x.clear();
              }
            } else if (end > from) {
              // the louder board's four mics; slow AGC so quiet speech reaches the spotter's range
              double e[2] = {0, 0};
              for (long long s = from; s < end; s++) for (int c = 0; c < NCH; c++) { double v = w.audio[(s - w.origin) * NCH + c]; e[c / 4] += v * v; }
              int b = e[1] > e[0];
              // like speech_events.speech_audio: with denoise on and a learned noise profile, align the four mics on the
              // tracked direction (delay-and-sum; within one board, so no cross-board offset is needed) and suppress
              // the persistent background; without a recent direction, just average them
              bool clean = dn && hasNoise;
              double delay[4] = {0, 0, 0, 0};
              if (clean && tw - lastShownT < 1.0 && lastShown.hasAz) {
                double az = lastShown.az * M_PI / 180, el = (lastShown.hasEl ? lastShown.el : 0) * M_PI / 180;
                double u[3] = {cos(el) * cos(az), cos(el) * sin(az), sin(el)}, cen[3] = {0, 0, 0};
                for (int c = 0; c < 4; c++) for (int q = 0; q < 3; q++) cen[q] += L.pos[4 * b + c][q] / 4;
                for (int c = 0; c < 4; c++) { double d = 0; for (int q = 0; q < 3; q++) d += (L.pos[4 * b + c][q] - cen[q]) * u[q]; delay[c] = d * RATE / 343.0; }
              }
              std::vector<double> raw(end - from);
              for (long long s = from; s < end; s++) {
                double v = 0;
                for (int c = 0; c < 4; c++) {
                  double t = (double)(s - w.origin) - delay[c];          // x_c(t - delay_c): the earlier mic waits
                  long long i0 = std::clamp((long long)floor(t), 0LL, (long long)WINDOW - 2); double fr = std::clamp(t - i0, 0.0, 1.0);
                  v += (1 - fr) * w.audio[i0 * NCH + 4 * b + c] + fr * w.audio[(i0 + 1) * NCH + 4 * b + c];
                }
                raw[s - from] = v / 4;
              }
              if (clean) {
                std::vector<double> prof(SpeechCleaner::NB);
                for (int k = 0; k < SpeechCleaner::NB; k++) { double m = 0; for (int c = 0; c < 4; c++) m += noiseSpec[(size_t)(4 * b + c) * SpeechCleaner::NB + k]; prof[k] = m / 4 / 2; }
                raw = cleaner.feed(raw, prof);
              } else cleaner.reset();
              std::vector<float> mono(raw.size()); double pk = 0;
              for (size_t i = 0; i < raw.size(); i++) { double v = raw[i] / FULL_SCALE; mono[i] = (float)v; pk = std::max(pk, std::fabs(v)); }
              agcPeak = std::max(pk, agcPeak * pow(.5, (end - from) / (3.0 * RATE)));   // peak halves every 3 s
              double gain = std::min(.5 / std::max(agcPeak, 1e-6), SENS_GAIN_MAX[g_sens]);
              for (auto &x : mono) x = (float)std::clamp(x * gain, -1.0, 1.0);
              fedUntil = end;
              if (a.engine == "vosk") {
                // decoded on its own thread so a slow Vosk result never delays localization
                while (!recent.empty() && recent.front().first <= monoW.usedUntil) recent.pop_front();
                monoW.push({std::move(mono), Estimate{}, "", w.arrival, tw, {recent.begin(), recent.end()}});
                continue;
              }
              double tk = now_s();
              std::vector<std::string> fired;
              if (auto k = kws.feed(mono); !k.empty()) fired.push_back(k);
              for (auto &kw : fired) {
                std::vector<Estimate> est5; for (auto &r : recent) est5.push_back(r.second);
                auto d = stable_direction(est5);
                double kwMs = (now_s() - w.arrival) * 1000, decMs = (now_s() - tk) * 1000;
                std::string ev = "{\"t\":\"event\",\"event\":\"speech\",\"engine\":\"" + a.engine + "\",\"keyword\":\"" + esc(kw) + "\",\"direction\":" + (d ? est_json(*d, false) : std::string("null")) +
                                 ",\"windows\":" + std::to_string(est5.size()) + ",\"lat\":{\"keyword_ms\":" + num(kwMs, 2) + ",\"decode_ms\":" + num(decMs, 2) + "}}";
                emit(ev);
              }
              // the next keyword (maybe the other player) gets its own windows, not this phrase's
              if (!fired.empty()) recent.clear();
            }
          }
        }
      }
    }
    if (now - lastRate >= 2) { mbps = (wireBytes - rateBytes) * 8e-6 / (now - lastRate); lastRate = now; rateBytes = wireBytes; }
    if (now - lastCounters > .25) {
      char b[512];
      snprintf(b, sizeof b, "{\"t\":\"status\",\"boards\":[%s,%s],\"gaps\":%lld,\"skips\":%lld,\"windows\":%lld,\"spi_crc_errors\":%lld,\"spi_queue_drops\":%lld,"
               "\"wifi_mbps\":%s,\"wifi_bytes\":%lld,\"wifi_datagrams\":%lld,\"wifi_records\":%lld,\"wifi_missing\":%lld,\"spi_speed_hz\":%u,\"wall\":%.3f}",
               now - lastPacket[0] < 1.5 ? "true" : "false", now - lastPacket[1] < 1.5 ? "true" : "false", windows.gaps, windows.format_skips, nwin,
               crcErrors, (long long)rdr.drops, num(mbps).c_str(), wireBytes, frames, received, missing, a.speed, wall_s());
      emit(b); lastCounters = now;
    }
  }
  { std::string m = "\nPAUSE\n"; if (write(sfd, m.data(), m.size()) < 0) {} }
  close(sfd);
  for (auto &wk : sep) wk.finish();
  monoW.finish();
  return 0;
}
