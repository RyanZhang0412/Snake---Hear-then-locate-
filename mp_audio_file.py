"""Analyze a local mono/stereo recording for explicitly simulated Snake replay.

These are numeric transient candidates, not ML-verified claps. A normal phone
recording is not the calibrated eight-channel array: a replay player and fixed
direction are assigned by the caller, never inferred from stereo audio.

PCM WAV files need only Python and NumPy. Other formats, such as M4A and MP3,
use local ffmpeg/ffprobe executables. No audio is sent to a remote service.
"""
import argparse
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import wave

import numpy as np


MAX_DURATION = 600.
DETECTOR_DEFAULTS = {
    "minimum_rms": .025, "rise_db": 10., "attack_db": 6., "decay_db": 8.,
    "minimum_band_ratio": .35, "minimum_flatness": .04, "refractory_seconds": .18,
}


def _rate(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 8000 <= value <= 192000:
        raise ValueError("sample rate must be an integer between 8000 and 192000")
    return value


def _channels(value):
    if value not in (1, 2):
        raise ValueError("file replay accepts mono or stereo, not calibrated multichannel-array audio")
    return value


def _audio_array(audio):
    samples = np.asarray(audio, dtype=float)
    if samples.ndim == 1:
        samples = samples[:, None]
    if samples.ndim != 2:
        raise ValueError("audio must be samples by channels")
    _channels(samples.shape[1])
    if not np.isfinite(samples).all() or np.any(np.abs(samples) > 1. + 1e-7):
        raise ValueError("audio must contain finite normalized PCM values between -1 and 1")
    return samples


def _resample(samples, source_rate, target_rate):
    """Windowed-sinc resampling, including an anti-alias filter for downsampling."""
    if source_rate == target_rate or not len(samples):
        return samples
    count = round(len(samples) * target_rate / source_rate)
    result = np.empty((count, samples.shape[1]), dtype=float)
    cutoff = .94 * min(1., target_rate / source_rate)
    radius = max(16, math.ceil(16. / cutoff))
    neighbours = np.arange(-radius + 1, radius + 1)
    for left in range(0, count, 4096):
        right = min(count, left + 4096)
        at = np.arange(left, right) * (source_rate / target_rate)
        index = np.floor(at).astype(np.int64)[:, None] + neighbours
        distance = at[:, None] - index
        taper = .5 + .5 * np.cos(np.pi * distance / radius)
        weight = cutoff * np.sinc(cutoff * distance) * taper
        weight *= (np.abs(distance) < radius) & (index >= 0) & (index < len(samples))
        weight /= np.maximum(weight.sum(axis=1, keepdims=True), 1e-12)
        result[left:right] = np.einsum("ij,ijc->ic", weight,
                                       samples[np.clip(index, 0, len(samples) - 1)])
    return result


def _read_pcm_wav(path):
    with wave.open(str(path), "rb") as source:
        channels = _channels(source.getnchannels())
        source_rate = _rate(source.getframerate())
        count = source.getnframes()
        width = source.getsampwidth()
        if source.getcomptype() != "NONE" or width not in (1, 2, 3, 4):
            raise wave.Error("unsupported PCM encoding")
        if count / source_rate > MAX_DURATION:
            raise ValueError("recording is longer than the ten-minute replay limit")
        raw = source.readframes(count)
    if len(raw) != count * channels * width:
        raise ValueError("WAV file ends before its declared sample count")
    if width == 1:
        values = (np.frombuffer(raw, np.uint8).astype(float) - 128.) / 128.
    elif width == 2:
        values = np.frombuffer(raw, "<i2").astype(float) / (2 ** 15)
    elif width == 3:
        octets = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
        packed = octets[:, 0] | (octets[:, 1] << 8) | (octets[:, 2] << 16)
        values = np.where(packed & 0x800000, packed - 0x1000000, packed).astype(float) / (2 ** 23)
    else:
        values = np.frombuffer(raw, "<i4").astype(float) / (2 ** 31)
    return values.reshape(-1, channels), {
        "source_sample_rate": source_rate, "source_channels": channels,
        "source_codec": f"pcm_s{width * 8}le" if width != 1 else "pcm_u8",
        "container_duration": count / source_rate, "decoder": "stdlib-wave",
    }


def _read_with_ffmpeg(path, target_rate):
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise RuntimeError("M4A/MP3 decoding needs ffmpeg and ffprobe; a PCM WAV works without them")
    probe = subprocess.run([
        ffprobe, "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "a:0",
        "-show_entries", "stream=codec_name,sample_rate,channels:format=duration", "-of", "json", str(path),
    ], capture_output=True, timeout=15, check=False)
    if probe.returncode:
        raise ValueError("Could not read the recording's audio stream")
    try:
        info = json.loads(probe.stdout)
        stream = info["streams"][0]
        channels = _channels(int(stream["channels"]))
        source_rate = _rate(int(stream["sample_rate"]))
        duration = float(info.get("format", {}).get("duration", 0.))
        if not math.isfinite(duration) or duration < 0 or duration > MAX_DURATION:
            raise ValueError("recording exceeds the ten-minute replay limit or has invalid duration")
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("No supported audio stream was found") from exc
    decoded = subprocess.run([
        ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-i", str(path),
        "-map", "0:a:0", "-vn", "-t", str(MAX_DURATION + 1), "-ac", str(channels),
        "-ar", str(target_rate), "-f", "f32le", "-acodec", "pcm_f32le", "pipe:1",
    ], capture_output=True, timeout=60, check=False)
    if decoded.returncode or len(decoded.stdout) % (4 * channels):
        raise ValueError("The recording could not be decoded")
    samples = np.frombuffer(decoded.stdout, "<f4").astype(float).reshape(-1, channels)
    if len(samples) / target_rate > MAX_DURATION:
        raise ValueError("recording is longer than the ten-minute replay limit")
    return samples, {
        "source_sample_rate": source_rate, "source_channels": channels,
        "source_codec": stream.get("codec_name", "unknown"),
        "container_duration": duration, "decoder": "ffmpeg",
    }


def decode_audio(path, rate=16000):
    """Return float samples x channels and explicit decode/level metadata.

    Channels stay separate. If decoding/resampling overshoots full scale, one
    shared gain is applied to the entire file, preserving relative event levels.
    The gain and original peak are reported; there is no per-event normalization.
    """
    rate = _rate(rate)
    path = Path(path).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Audio recording not found: {path.name}")
    if path.suffix.casefold() in (".wav", ".wave"):
        try:
            samples, metadata = _read_pcm_wav(path)
            samples = _resample(samples, metadata["source_sample_rate"], rate)
            if metadata["source_sample_rate"] != rate:
                metadata["decoder"] += "+windowed-sinc-resample"
        except (EOFError, wave.Error):
            samples, metadata = _read_with_ffmpeg(path, rate)
    else:
        samples, metadata = _read_with_ffmpeg(path, rate)
    if not len(samples) or not np.isfinite(samples).all():
        raise ValueError("The decoded recording is empty or contains invalid samples")
    peak = float(np.max(np.abs(samples)))
    gain = 1. / peak if peak > 1. else 1.
    if gain != 1.:
        samples *= gain
    metadata.update(
        audio_source=path.name, sample_rate=rate, channels=int(samples.shape[1]),
        frames=len(samples), duration=len(samples) / rate,
        peak_before_scaling=peak, global_gain=gain, globally_scaled=gain != 1.,
    )
    return samples, metadata


def detect_transients(audio, rate, *, minimum_rms=.025, rise_db=10., attack_db=6., decay_db=8.,
                      minimum_band_ratio=.35, minimum_flatness=.04, refractory_seconds=.18):
    """Find loud, fast, broadband attacks, labeling every result as a candidate.

    RMS averages channel energies, so opposite-polarity stereo cannot cancel.
    Event ``at`` is the center of the maximum 16 ms RMS window, on a 4 ms grid.
    This timing convention is independent of decoding/transport latency.
    """
    rate = _rate(rate)
    samples = _audio_array(audio)
    for name, value in (
        ("minimum_rms", minimum_rms), ("rise_db", rise_db), ("attack_db", attack_db),
        ("decay_db", decay_db), ("minimum_band_ratio", minimum_band_ratio),
        ("minimum_flatness", minimum_flatness), ("refractory_seconds", refractory_seconds),
    ):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"{name} must be a finite nonnegative number")
    if minimum_rms > 1 or minimum_band_ratio > 1 or minimum_flatness > 1 or refractory_seconds > 2:
        raise ValueError("transient thresholds are outside their supported range")
    window, hop = round(.016 * rate), max(1, round(.004 * rate))
    if len(samples) < window + 2 * hop:
        return []
    starts = np.arange(0, len(samples) - window + 1, hop)
    sums = np.vstack((np.zeros((1, samples.shape[1])), np.cumsum(samples, axis=0)))
    squares = np.vstack((np.zeros((1, samples.shape[1])), np.cumsum(samples ** 2, axis=0)))
    mean = (sums[starts + window] - sums[starts]) / window
    energy = (squares[starts + window] - squares[starts]) / window - mean ** 2
    rms = np.sqrt(np.maximum(0., energy.mean(axis=1)))
    times = (starts + window // 2) / rate
    candidates = []

    def median_region(center, lo, hi):
        first = int(np.searchsorted(times, center + lo))
        last = int(np.searchsorted(times, center + hi))
        if first >= last:
            return 1e-7
        return max(float(np.median(rms[first:last])), 1e-7)

    for index in range(1, len(rms) - 1):
        level = float(rms[index])
        if level < minimum_rms or level <= rms[index - 1] or level < rms[index + 1]:
            continue
        at = float(times[index])
        background = median_region(at, -.25, -.04)
        before = max(background, median_region(at, -.048, -.020))
        after = median_region(at, .040, .104)
        rise = 20. * math.log10(max(level, 1e-12) / background)
        attack = 20. * math.log10(max(level, 1e-12) / before)
        decay = 20. * math.log10(max(level, 1e-12) / after)
        if rise < rise_db or attack < attack_db or decay < decay_db:
            continue
        center = int(starts[index] + window // 2)
        left, right = max(0, center - window), min(len(samples), center + window)
        clip = samples[left:right]
        centered = clip - clip.mean(axis=0)
        spectrum = np.fft.rfft(centered * np.hanning(len(clip))[:, None], axis=0)
        power = np.mean(np.abs(spectrum) ** 2, axis=1)
        frequencies = np.fft.rfftfreq(len(clip), 1. / rate)
        band = (frequencies >= 700.) & (frequencies <= min(6500., .45 * rate))
        total = float(power.sum())
        band_ratio = float(power[band].sum() / max(total, 1e-30))
        floor = max(1e-30, float(power.max()) * 1e-12)
        flatness = float(np.exp(np.mean(np.log(power[band] + floor))) /
                         max(float(np.mean(power[band])), floor))
        if band_ratio < minimum_band_ratio or flatness < minimum_flatness:
            continue
        candidates.append({
            "at": at, "sample": center, "rms": level,
            "peak": float(np.max(np.abs(clip))), "label": "transient_candidate",
            "rise_db": rise, "attack_db": attack, "decay_db": decay,
            "band_ratio": band_ratio, "spectral_flatness": flatness,
        })
    # Keep the strongest window of each attack, avoiding multiple controls from
    # ringing/tails. No amplitudes are changed by this selection.
    chosen = []
    for candidate in sorted(candidates, key=lambda item: item["rms"], reverse=True):
        if all(abs(candidate["at"] - other["at"]) >= refractory_seconds for other in chosen):
            chosen.append(candidate)
    return sorted(chosen, key=lambda item: item["at"])


def build_replay_plan(path, player_id="p1", azimuth=90., elevation=0., reference_rms=.12):
    """Analyze file levels and assign one explicitly simulated player/direction."""
    if not isinstance(player_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}", player_id):
        raise ValueError("player_id must be a simple identifier")
    for name, value, lo, hi in (("azimuth", azimuth, -36000., 36000.),
                                ("elevation", elevation, -90., 90.),
                                ("reference_rms", reference_rms, 1e-6, 1.)):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not lo <= value <= hi:
            raise ValueError(f"invalid {name}")
    azimuth = float(azimuth) % 360.
    elevation, reference_rms = float(elevation), float(reference_rms)
    audio, metadata = decode_audio(path)
    events = detect_transients(audio, metadata["sample_rate"])
    az, el = math.radians(azimuth), math.radians(elevation)
    direction = [math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el)]
    for event in events:
        weight = event["rms"] / reference_rms
        event.update(player_id=player_id, weight=weight, speed=min(1.8, weight),
                     dir=direction.copy(), direction_source="assigned_simulation")
    return {
        "schema": "acoustic-snake-audio-replay/v1", "source": metadata,
        "player": {"id": player_id, "azimuth": azimuth, "elevation": elevation,
                   "direction_source": "assigned_simulation"},
        "reference_rms": reference_rms, "event_count": len(events), "events": events,
        "detector": {"label": "transient_candidate", "method": "numeric_envelope_and_broadband_gate",
                     "rms_window_seconds": .016, "hop_seconds": .004,
                     "band_hz": [700., 6500.], **DETECTOR_DEFAULTS},
        "notes": [
            "Numeric transient candidates have not been verified by a clap-classification model.",
            "Player identity and direction are assigned for replay, not measured from mono/stereo audio.",
            "Levels retain relative recording amplitudes; no per-event normalization is applied.",
        ],
    }


def write_pcm16_wav(path, audio, rate=16000):
    """Create a portable WAV without overwriting an existing file."""
    rate = _rate(rate)
    samples = _audio_array(audio)
    pcm = np.clip(np.rint(samples * 32768.), -32768, 32767).astype("<i2")
    with Path(path).open("xb") as destination:
        with wave.open(destination, "wb") as output:
            output.setnchannels(samples.shape[1])
            output.setsampwidth(2)
            output.setframerate(rate)
            output.writeframes(pcm.tobytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--analyze", action="store_true", help="print analysis JSON; no game controls are sent")
    parser.add_argument("--player", default="p1")
    parser.add_argument("--azimuth", type=float, default=90.)
    parser.add_argument("--elevation", type=float, default=0.)
    parser.add_argument("--reference-rms", type=float, default=.12)
    parser.add_argument("--output", type=Path, help="create a JSON analysis file instead of printing it")
    parser.add_argument("--write-wav", type=Path, help="also create a decoded stereo/mono PCM16 WAV")
    args = parser.parse_args()
    try:
        plan = build_replay_plan(args.recording, args.player, args.azimuth, args.elevation, args.reference_rms)
        rendered = json.dumps(plan, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        if args.write_wav is not None:
            audio, metadata = decode_audio(args.recording)
            write_pcm16_wav(args.write_wav, audio, metadata["sample_rate"])
        if args.output is not None:
            with args.output.open("x", encoding="utf-8") as destination:
                destination.write(rendered)
        else:
            print(rendered, end="")
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
