"""Looping background videos: import, thumbnails and lookup.

Uploads are converted once to the sign's own format (1920x1080, 30 fps, H.264, no sound),
so every render afterwards is quick and predictable whatever was uploaded.
"""
import json
import os
import shutil
import subprocess
import uuid

from . import db

DIR = os.path.join(db.DATA_DIR, "backgrounds")
MAX_BYTES = 1024 ** 3          # 1 GB per upload
MAX_SECONDS = 120
SPARE_BYTES = 300 * 1024 ** 2  # always leave this much disk for Beacon itself
DEFAULT_DIM = 50               # percent darker


class BadVideo(ValueError):
    pass


def temp_path():
    os.makedirs(DIR, exist_ok=True)
    return os.path.join(DIR, f"{uuid.uuid4().hex}.upload")


def room_for(size):
    os.makedirs(DIR, exist_ok=True)
    return shutil.disk_usage(DIR).free - SPARE_BYTES >= size


def clean_temp():
    """Remove half-finished uploads left by a restart."""
    if not os.path.isdir(DIR):
        return
    for f in os.listdir(DIR):
        if f.endswith((".upload", ".part")):
            os.remove(os.path.join(DIR, f))


def video_path(bg):
    return os.path.join(DIR, bg["file"])


def thumb_path(bg):
    return os.path.splitext(video_path(bg))[0] + ".jpg"


def usable(background_id):
    """The background for this id, or None for plain black (including when its file is gone)."""
    bg = db.get_background(background_id) if background_id else None
    return bg if bg and os.path.isfile(video_path(bg)) else None


def _probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=codec_type:format=duration", "-of", "json", path],
                         capture_output=True, text=True, timeout=60)
    try:
        info = json.loads(out.stdout or "{}")
        seconds = float(info["format"]["duration"])
        if not info["streams"]:
            raise KeyError("streams")
    except (KeyError, ValueError, TypeError):
        raise BadVideo("That file isn't a video Beacon can read. Try an MP4 or MOV.")
    if seconds > MAX_SECONDS:
        raise BadVideo(f"That video is {seconds:.0f} seconds long. Loops can be up to {MAX_SECONDS} seconds.")
    return seconds


def _ffmpeg(args):
    res = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args], capture_output=True, text=True)
    if res.returncode != 0:
        raise BadVideo(f"Couldn't convert that video: {res.stderr.strip()[-300:]}")


def add(source, name):
    """Convert an uploaded file and save it. The caller removes `source`."""
    _probe(source)
    stem = uuid.uuid4().hex
    out = os.path.join(DIR, stem + ".mp4")
    thumb = os.path.join(DIR, stem + ".jpg")
    try:
        _ffmpeg(["-i", source, "-map", "0:v:0", "-an", "-sn", "-dn",
                 "-vf", "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1,fps=30,format=yuv420p",
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-movflags", "+faststart",
                 "-f", "mp4", out + ".part"])
        os.replace(out + ".part", out)
        seconds = _probe(out)
        _ffmpeg(["-ss", f"{seconds / 2:.3f}", "-i", out, "-frames:v", "1", "-q:v", "3", thumb])
        return db.add_background(name.strip()[:80] or "Background", os.path.basename(out), seconds, DEFAULT_DIM)
    except Exception:
        for p in (out + ".part", out, thumb):
            if os.path.isfile(p):
                os.remove(p)
        raise


def delete(bg):
    db.delete_background(bg["id"])
    for p in (video_path(bg), thumb_path(bg)):
        if os.path.isfile(p):
            os.remove(p)
