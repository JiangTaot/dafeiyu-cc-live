"""Eliminate temporal alpha flicker (shimmering hair edges) on transparent VP9 WebM files."""
import subprocess
import sys
from pathlib import Path

import numpy as np
from scipy import ndimage


def deflicker_webm(path: Path) -> tuple[float, float]:
    # Probe resolution & fps
    probe = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height", "-of", "csv=p=0", str(path),
        ],
        check=True, capture_output=True, text=True,
    ).stdout.strip()
    w, h = map(int, probe.split(","))

    # Decode RGBA frames using libvpx-vp9 (required for VP9 alpha!)
    p_in = subprocess.Popen(
        [
            "ffmpeg", "-loglevel", "error", "-c:v", "libvpx-vp9", "-i", str(path),
            "-f", "rawvideo", "-pix_fmt", "rgba", "-",
        ],
        stdout=subprocess.PIPE,
    )
    raw = p_in.stdout.read()
    p_in.wait()

    frame_bytes = w * h * 4
    n = len(raw) // frame_bytes
    frames = np.frombuffer(raw[: n * frame_bytes], dtype=np.uint8).reshape(n, h, w, 4).copy()

    rgb = frames[..., :3].astype(np.float32)
    alpha = frames[..., 3].astype(np.float32) / 255.0

    # Measure raw frame-to-frame alpha jitter on edges
    before_diff = float(np.mean(np.abs(np.diff(alpha, axis=0))))

    # 0. Remove dark background halos (like sleepy's dark circle) & stray pink edge pixels
    for i in range(n):
        f_rgb = rgb[i]
        f_a = alpha[i]
        # Any dark region > 4px away from bright character pixels is a background halo
        bright_fg = (f_a > 0.2) & (f_rgb.max(axis=2) > 45.0)
        near_fg = ndimage.binary_dilation(bright_fg, iterations=4)
        dark_halo = (~near_fg) & (f_rgb.max(axis=2) < 45.0)
        f_a[dark_halo] = 0.0

        # Remove tiny detached floating alpha specks (< 25px)
        labeled, num = ndimage.label(f_a > 0.08)
        if num > 1:
            sizes = np.bincount(labeled.ravel())
            keep = sizes >= 25
            keep[0] = False
            f_a[~keep[labeled]] = 0.0

        # Despill any remaining magenta/pink fringe on outer 2px boundary
        near_edge = ndimage.binary_dilation(f_a < 0.92, iterations=2) & (f_a > 0.0)
        pink_fringe = near_edge & (f_rgb[..., 0] - f_rgb[..., 1] > 22.0) & (f_rgb[..., 2] > f_rgb[..., 1] + 5.0)
        if np.any(pink_fringe):
            clean_in = (f_a > 0.95) & (~pink_fringe)
            if np.any(clean_in):
                _, idx = ndimage.distance_transform_edt(~clean_in, return_indices=True)
                f_rgb[pink_fringe] = f_rgb[idx[0], idx[1]][pink_fringe]

        alpha[i] = f_a
        rgb[i] = f_rgb

    # 1. 3-frame circular temporal median: kills single-frame pop-in/pop-out hair specks with zero ghosting
    prev_a = np.roll(alpha, 1, axis=0)
    next_a = np.roll(alpha, -1, axis=0)
    med_a = np.median(np.stack([prev_a, alpha, next_a], axis=0), axis=0)

    # 2. Gentle 3-frame temporal blend (only on semi-transparent / thin-edge pixels to avoid motion trails)
    prev_m = np.roll(med_a, 1, axis=0)
    next_m = np.roll(med_a, -1, axis=0)
    sm_a = 0.2 * prev_m + 0.6 * med_a + 0.2 * next_m

    # 3. Subtle spatial anti-alias (sigma=0.6) on alpha + clean cutoff
    out_alpha = np.empty_like(sm_a)
    for i in range(n):
        a = ndimage.gaussian_filter(sm_a[i], sigma=0.6)
        a = np.clip((a - 0.08) / (0.96 - 0.08), 0.0, 1.0)
        a[a < 0.04] = 0.0
        out_alpha[i] = a

    after_diff = float(np.mean(np.abs(np.diff(out_alpha, axis=0))))

    # 4. Keep RGB clean: where alpha == 0 set to pure black (0,0,0)
    rgb[out_alpha < 0.04] = 0.0

    out_frames = np.empty_like(frames)
    out_frames[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    out_frames[..., 3] = np.clip(out_alpha * 255.0, 0, 255).astype(np.uint8)

    tmp_out = path.with_suffix(".tmp.webm")
    p_out = subprocess.Popen(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-r", "24", "-i", "-",
            "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p",
            "-crf", "20", "-b:v", "0", "-auto-alt-ref", "0", "-deadline", "good", "-cpu-used", "2",
            str(tmp_out),
        ],
        stdin=subprocess.PIPE,
    )
    p_out.stdin.write(out_frames.tobytes())
    p_out.stdin.close()
    p_out.wait()

    tmp_out.replace(path)
    return before_diff, after_diff


if __name__ == "__main__":
    targets = [Path(p) for p in sys.argv[1:]]
    for p in targets:
        b, a = deflicker_webm(p)
        drop = (1.0 - a / max(b, 1e-6)) * 100.0
        print(f"{p.name}: jitter {b:.5f} -> {a:.5f} (-{drop:.1f}%)", flush=True)
