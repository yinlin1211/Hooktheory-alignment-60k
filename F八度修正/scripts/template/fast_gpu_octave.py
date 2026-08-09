#!/usr/bin/env python3
"""Benchmark a chunked PyTorch CUDA CQT/STFT extractor on one MIR-ST500 mix."""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import torch
import torch.nn.functional as F


DEFAULT_AUDIO = Path(
    "/mnt/ssd/lian/给claudecode/论文复现/benchmark/"
    "MIR-ST500_cache/1/Mixture.m4a"
)
SR = 22050
HOP_LENGTH = 110
N_FFT = 4096
FMIN_MIDI = 5
BINS_PER_OCTAVE = 12
CHUNK_FRAMES = 2048


@dataclass(frozen=True)
class FeatureConfig:
    sample_rate: int = SR
    hop_length: int = HOP_LENGTH
    n_fft: int = N_FFT
    fmin_midi: int = FMIN_MIDI
    bins_per_octave: int = BINS_PER_OCTAVE
    chunk_frames: int = CHUNK_FRAMES

    @property
    def fmin_hz(self) -> float:
        return 440.0 * 2.0 ** ((self.fmin_midi - 69.0) / 12.0)

    @property
    def n_cqt_bins(self) -> int:
        nyquist = self.sample_rate / 2.0
        return (
            int(
                math.floor(
                    self.bins_per_octave * math.log2(nyquist / self.fmin_hz)
                )
            )
            + 1
        )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Compare CPU and PyTorch CUDA CQT/STFT extraction on exactly one "
            "MIR-ST500 mixture."
        )
    )
    parser.add_argument(
        "--audio",
        type=Path,
        default=DEFAULT_AUDIO,
        help="A single MIR-ST500 Mixture.m4a file.",
    )
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--chunk-frames", type=int, default=CHUNK_FRAMES)
    return parser.parse_args()


def validate_args(args: argparse.Namespace) -> None:
    if not args.audio.is_file():
        raise FileNotFoundError(f"Audio file not found: {args.audio}")
    if args.audio.name.lower() != "mixture.m4a":
        raise ValueError("--audio must point to one MIR-ST500 Mixture.m4a file")
    if args.runs < 1 or args.warmup < 0:
        raise ValueError("--runs must be >= 1 and --warmup must be >= 0")
    if args.chunk_frames < 1:
        raise ValueError("--chunk-frames must be >= 1")
    if not args.device.startswith("cuda"):
        raise ValueError("--device must be a CUDA device")
    if not torch.cuda.is_available():
        raise RuntimeError("PyTorch CUDA is required but is not available")


def decode_audio(path: Path, sample_rate: int) -> torch.Tensor:
    command = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "f32le",
        "pipe:1",
    ]
    completed = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    )
    audio = torch.frombuffer(bytearray(completed.stdout), dtype=torch.float32)
    if audio.numel() == 0:
        raise RuntimeError(f"Decoded audio is empty: {path}")
    return audio


def make_cqt_filterbank(config: FeatureConfig) -> torch.Tensor:
    """Build area-normalized geometric triangular filters over STFT bins."""
    fft_frequencies = torch.linspace(
        0.0,
        config.sample_rate / 2.0,
        config.n_fft // 2 + 1,
        dtype=torch.float32,
    )
    centers = config.fmin_hz * torch.pow(
        2.0,
        torch.arange(config.n_cqt_bins, dtype=torch.float32)
        / config.bins_per_octave,
    )
    half_bin_ratio = 2.0 ** (0.5 / config.bins_per_octave)
    left_edges = centers / half_bin_ratio
    right_edges = centers * half_bin_ratio

    left_width = (centers - left_edges).clamp_min(torch.finfo(torch.float32).eps)
    right_width = (
        right_edges - centers
    ).clamp_min(torch.finfo(torch.float32).eps)
    rising = (fft_frequencies[None, :] - left_edges[:, None]) / left_width[:, None]
    falling = (
        right_edges[:, None] - fft_frequencies[None, :]
    ) / right_width[:, None]
    filters = torch.minimum(rising, falling).clamp_min(0.0)

    # Low CQT bands can be narrower than one FFT bin. Keep every row valid by
    # assigning such bands to their nearest resolvable STFT frequency.
    empty_rows = filters.sum(dim=1) == 0
    if empty_rows.any():
        nearest = torch.round(
            centers[empty_rows] * config.n_fft / config.sample_rate
        ).long()
        nearest.clamp_(0, config.n_fft // 2)
        filters[empty_rows] = 0.0
        filters[empty_rows, nearest] = 1.0

    return filters / filters.sum(dim=1, keepdim=True)


class FastCQTSTFT:
    """Chunked STFT plus a constant-Q-spaced magnitude filter bank."""

    def __init__(self, config: FeatureConfig, device: torch.device) -> None:
        self.config = config
        self.device = device
        self.window = torch.hann_window(
            config.n_fft, dtype=torch.float32, device=device
        )
        self.cqt_filterbank = make_cqt_filterbank(config).to(device)

    @torch.inference_mode()
    def __call__(self, audio: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        config = self.config
        if audio.ndim != 1:
            raise ValueError(f"Expected mono audio [samples], got {audio.shape}")
        if audio.device != self.device:
            raise ValueError(f"Expected audio on {self.device}, got {audio.device}")

        padded = F.pad(audio, (config.n_fft // 2, config.n_fft // 2))
        total_frames = 1 + audio.numel() // config.hop_length
        stft_feature = torch.empty(
            (config.n_fft // 2 + 1, total_frames),
            dtype=torch.float32,
            device=self.device,
        )
        cqt_feature = torch.empty(
            (config.n_cqt_bins, total_frames),
            dtype=torch.float32,
            device=self.device,
        )

        for frame_start in range(0, total_frames, config.chunk_frames):
            frame_end = min(total_frames, frame_start + config.chunk_frames)
            sample_start = frame_start * config.hop_length
            sample_end = (
                (frame_end - 1) * config.hop_length + config.n_fft
            )
            chunk = padded[sample_start:sample_end]
            spectrum = torch.stft(
                chunk,
                n_fft=config.n_fft,
                hop_length=config.hop_length,
                win_length=config.n_fft,
                window=self.window,
                center=False,
                return_complex=True,
            )
            magnitude = spectrum.abs()
            stft_feature[:, frame_start:frame_end] = torch.log1p(magnitude)
            cqt_feature[:, frame_start:frame_end] = torch.log1p(
                self.cqt_filterbank @ magnitude
            )

        return cqt_feature, stft_feature


def synchronize(device: torch.device) -> None:
    if device.type == "cuda":
        torch.cuda.synchronize(device)


def benchmark(
    extractor: FastCQTSTFT,
    audio: torch.Tensor,
    warmup: int,
    runs: int,
) -> tuple[tuple[torch.Tensor, torch.Tensor], list[float]]:
    for _ in range(warmup):
        output = extractor(audio)
        synchronize(extractor.device)
        del output

    timings: list[float] = []
    output: tuple[torch.Tensor, torch.Tensor] | None = None
    for run_index in range(runs):
        synchronize(extractor.device)
        started = time.perf_counter()
        current = extractor(audio)
        synchronize(extractor.device)
        timings.append(time.perf_counter() - started)
        if run_index + 1 == runs:
            output = current
        else:
            del current
    assert output is not None
    return output, timings


def summarize_timings(values: list[float]) -> dict[str, float | list[float]]:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        median = ordered[middle]
    else:
        median = 0.5 * (ordered[middle - 1] + ordered[middle])
    return {
        "seconds": values,
        "mean_seconds": sum(values) / len(values),
        "median_seconds": median,
        "min_seconds": min(values),
    }


def tensor_difference(cpu: torch.Tensor, gpu: torch.Tensor) -> dict[str, float]:
    gpu_cpu = gpu.cpu()
    difference = (cpu - gpu_cpu).abs()
    return {
        "max_abs": difference.max().item(),
        "mean_abs": difference.mean().item(),
    }


def main() -> None:
    args = parse_args()
    validate_args(args)
    config = FeatureConfig(chunk_frames=args.chunk_frames)
    cuda_device = torch.device(args.device)

    decode_started = time.perf_counter()
    audio_cpu = decode_audio(args.audio, config.sample_rate)
    decode_seconds = time.perf_counter() - decode_started
    audio_gpu = audio_cpu.to(cuda_device)
    synchronize(cuda_device)

    cpu_extractor = FastCQTSTFT(config, torch.device("cpu"))
    gpu_extractor = FastCQTSTFT(config, cuda_device)
    cpu_output, cpu_timings = benchmark(
        cpu_extractor, audio_cpu, args.warmup, args.runs
    )
    gpu_output, gpu_timings = benchmark(
        gpu_extractor, audio_gpu, args.warmup, args.runs
    )
    cpu_cqt, cpu_stft = cpu_output
    gpu_cqt, gpu_stft = gpu_output

    expected_frames = 1 + audio_cpu.numel() // config.hop_length
    expected_cqt_shape = [config.n_cqt_bins, expected_frames]
    expected_stft_shape = [config.n_fft // 2 + 1, expected_frames]
    shape_match = (
        list(cpu_cqt.shape)
        == list(gpu_cqt.shape)
        == expected_cqt_shape
        and list(cpu_stft.shape)
        == list(gpu_stft.shape)
        == expected_stft_shape
    )
    finite = all(
        torch.isfinite(feature).all().item()
        for feature in (cpu_cqt, cpu_stft, gpu_cqt, gpu_stft)
    )

    cpu_summary = summarize_timings(cpu_timings)
    gpu_summary = summarize_timings(gpu_timings)
    result = {
        "agent_context": {
            "CODEX_THREAD_ID": os.environ.get("CODEX_THREAD_ID"),
        },
        "audio": {
            "path": str(args.audio.resolve()),
            "files_processed": 1,
            "samples": audio_cpu.numel(),
            "duration_seconds": audio_cpu.numel() / config.sample_rate,
            "decode_seconds": decode_seconds,
        },
        "config": {
            "sample_rate": config.sample_rate,
            "hop_length": config.hop_length,
            "n_fft": config.n_fft,
            "fmin_midi": config.fmin_midi,
            "fmin_hz": config.fmin_hz,
            "bins_per_octave": config.bins_per_octave,
            "n_cqt_bins": config.n_cqt_bins,
            "chunk_frames": config.chunk_frames,
            "representation": "log1p(magnitude)",
        },
        "device": {
            "requested": args.device,
            "name": torch.cuda.get_device_name(cuda_device),
            "torch": torch.__version__,
            "cuda": torch.version.cuda,
        },
        "shape_comparison": {
            "expected_cqt": expected_cqt_shape,
            "cpu_cqt": list(cpu_cqt.shape),
            "gpu_cqt": list(gpu_cqt.shape),
            "expected_stft": expected_stft_shape,
            "cpu_stft": list(cpu_stft.shape),
            "gpu_stft": list(gpu_stft.shape),
            "match": shape_match,
        },
        "numerical_comparison": {
            "cqt": tensor_difference(cpu_cqt, gpu_cqt),
            "stft": tensor_difference(cpu_stft, gpu_stft),
            "all_finite": finite,
        },
        "runtime": {
            "runs": args.runs,
            "warmup": args.warmup,
            "cpu": cpu_summary,
            "gpu": gpu_summary,
            "speedup_cpu_mean_over_gpu_mean": (
                cpu_summary["mean_seconds"] / gpu_summary["mean_seconds"]
            ),
        },
        "passed": shape_match and finite,
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
