"""Cut, reframe to 9:16, burn in captions and even out loudness with one FFmpeg run per clip."""

from __future__ import annotations

import os

from .media import run
from .reframe import CropPlan


def render_clip(video_path: str, start: float, end: float, plan: CropPlan,
                ass_name: str | None, out_path: str, has_audio: bool,
                out_w: int = 1080, out_h: int = 1920, crf: int = 20,
                preset: str = "medium") -> None:
    """ass_name must be a file name inside the folder of out_path.

    FFmpeg runs from that folder so subtitle paths never need escaping
    (Windows drive letters break the subtitles filter otherwise).
    """
    out_dir = os.path.dirname(os.path.abspath(out_path))
    x_expr = plan.x_expression().replace(",", "\\,")
    vf = (
        f"crop=w={plan.crop_w}:h={plan.crop_h}:x='{x_expr}':"
        f"y={plan.y if plan.y is not None else f'(ih-{plan.crop_h})/2'},"
        f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease:flags=lanczos,"
        f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1"
    )
    if ass_name:
        vf += f",ass={ass_name}"

    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-ss", f"{start:.3f}", "-to", f"{end:.3f}", "-i", os.path.abspath(video_path),
        "-vf", vf,
        "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
        "-r", "30", "-movflags", "+faststart",
    ]
    if has_audio:
        cmd += ["-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "160k", "-ar", "48000"]
    else:
        cmd += ["-an"]
    cmd.append(os.path.basename(out_path))
    run(cmd, cwd=out_dir)
