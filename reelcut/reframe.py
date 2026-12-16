"""Find where to crop a landscape video so the speaker stays in a 9:16 frame.

Approach (kept simple so the crop never jitters):
1. Sample frames a few times a second inside the clip.
2. Detect camera cuts by comparing colour histograms of neighbouring samples.
3. Detect faces in each sample (OpenCV's built-in face detector, no download).
4. For each shot, hold one steady crop centred on the face seen most often.
   Shots with no face keep the previous shot's crop, or the centre.

Result: a list of (shot_start_seconds, crop_x) steps that FFmpeg's crop filter
switches between exactly on the cuts.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass
class CropPlan:
    crop_w: int
    crop_h: int
    steps: list[tuple[float, int]]  # (time from clip start, x offset)
    y: int | None = None            # top edge; None = centred vertically
    speakers: list | None = None    # for split screens: (time, panel) steps, 0 = left

    def x_expression(self) -> str:
        """FFmpeg expression for crop x, switching value at each shot start."""
        if len(self.steps) == 1:
            return str(self.steps[0][1])
        # Build nested if(lt(t,T_next),X_current, ...) from the end backwards.
        expr = str(self.steps[-1][1])
        for i in range(len(self.steps) - 2, -1, -1):
            t_next = self.steps[i + 1][0]
            expr = f"if(lt(t,{t_next:.3f}),{self.steps[i][1]},{expr})"
        return expr


_face_cascade = None


def _faces(gray: np.ndarray) -> list[tuple[int, int, int, int]]:
    global _face_cascade
    if _face_cascade is None:
        _face_cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        )
    min_side = max(24, gray.shape[0] // 14)
    found = _face_cascade.detectMultiScale(
        gray, scaleFactor=1.1, minNeighbors=6, minSize=(min_side, min_side)
    )
    return [tuple(map(int, f)) for f in found]


def _hist(frame: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    h = cv2.calcHist([hsv], [0, 1], None, [32, 32], [0, 180, 0, 256])
    return cv2.normalize(h, h).flatten()


def plan_crop(video_path: str, start: float, end: float, width: int, height: int,
              sample_fps: float = 4.0, cut_threshold: float = 0.55,
              aspect: float = 9 / 16) -> CropPlan:
    crop_h = height - (height % 2)
    crop_w = int(round(crop_h * aspect))
    crop_w -= crop_w % 2
    if crop_w >= width:
        # Already as narrow as 9:16 (or narrower): no horizontal crop needed.
        crop_w = width - (width % 2)
        crop_h = min(height, int(round(crop_w / aspect)))
        crop_h -= crop_h % 2
        return CropPlan(crop_w, crop_h, [(0.0, 0)])

    center_x = (width - crop_w) // 2
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return CropPlan(crop_w, crop_h, [(0.0, center_x)])

    # Decode sequentially from the clip start, keeping every Nth frame.
    cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
    samples: list[tuple[float, np.ndarray, list]] = []
    step = 1.0 / sample_fps
    next_t = start
    scale = 480.0 / height if height > 480 else 1.0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000.0
        if t > end:
            break
        if t + 1e-3 < next_t:
            continue
        next_t = t + step
        small = cv2.resize(frame, None, fx=scale, fy=scale) if scale != 1.0 else frame
        gray = cv2.equalizeHist(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY))
        faces = [(int(x / scale), int(y / scale), int(w / scale), int(h / scale))
                 for x, y, w, h in _faces(gray)]
        samples.append((t - start, _hist(small), faces))
    cap.release()

    if not samples:
        return CropPlan(crop_w, crop_h, [(0.0, center_x)])

    # Split into shots at camera cuts.
    shots: list[list[tuple[float, list]]] = [[(samples[0][0], samples[0][2])]]
    for (t_prev, h_prev, _), (t, h, faces) in zip(samples, samples[1:]):
        similarity = cv2.compareHist(h_prev, h, cv2.HISTCMP_CORREL)
        if similarity < cut_threshold:
            shots.append([])
        shots[-1].append((t, faces))

    steps: list[tuple[float, int]] = []
    last_x = center_x
    for shot in shots:
        shot_start = 0.0 if not steps else shot[0][0]
        centers = []
        for _, faces in shot:
            if faces:
                x, y, w, h = max(faces, key=lambda f: f[2] * f[3])  # biggest face
                centers.append(x + w / 2)
        if len(centers) >= max(1, len(shot) * 0.25):
            target = _dominant(centers, crop_w)
            x = int(round(target - crop_w / 2))
            x = max(0, min(width - crop_w, x))
            x -= x % 2
        else:
            x = last_x
        if steps and steps[-1][1] == x:
            continue  # same framing as before: no need for a new step
        steps.append((shot_start, x))
        last_x = x
    if not steps:
        steps = [(0.0, center_x)]
    return CropPlan(crop_w, crop_h, steps)


def _dominant(centers: list[float], crop_w: int) -> float:
    """Centre of the face position seen most often (handles two-person shots)."""
    arr = np.sort(np.array(centers))
    best_count, best_mid = 0, float(np.median(arr))
    half = crop_w * 0.25
    for c in arr:
        group = arr[np.abs(arr - c) <= half]
        if len(group) > best_count:
            best_count, best_mid = len(group), float(np.median(group))
    return best_mid


def plan_for_speakers(result: dict, width: int, height: int, aspect: float = 9 / 16) -> CropPlan:
    """Crop that stays inside the active speaker's panel, centred on their face."""
    panels = result["panels"]
    pw = min(p.width for p in panels)
    crop_h = height - (height % 2)
    crop_w = int(round(crop_h * aspect))
    y = None
    if crop_w > pw:  # tall, narrow panels: use the panel's full width and crop height instead
        crop_w = pw - (pw % 2)
        crop_h = int(round(crop_w / aspect))
        crop_h -= crop_h % 2
    crop_w -= crop_w % 2
    xs = []
    for p in panels:
        x = int(round(p.face_x - crop_w / 2))
        x = max(p.x0, min(p.x0 + p.width - crop_w, x))
        xs.append(x - (x % 2))
    if crop_h < height:
        fy = float(np.median([p.face_y for p in panels]))
        y = int(max(0, min(height - crop_h, fy - crop_h * 0.42)))
        y -= y % 2
    steps = [(t, xs[panel]) for t, panel in result["steps"]]
    return CropPlan(crop_w, crop_h, steps, y=y, speakers=result["steps"])
