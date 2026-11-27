"""Attach a separate caption rail below one continuous screen recording."""
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
from contextlib import suppress

from PIL import Image, ImageDraw, ImageFont


def font(size, bold=False):
    suffix = " Bold" if bold else ""
    filenames = [
        os.environ.get("DEMO_FONT_BOLD" if bold else "DEMO_FONT"),
        f"/System/Library/Fonts/Supplemental/Arial{suffix}.ttf",
        "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf",
    ]
    for filename in filter(None, filenames):
        try:
            return ImageFont.truetype(filename, size)
        except OSError:
            continue
    raise RuntimeError("Install DejaVu Sans or set DEMO_FONT and DEMO_FONT_BOLD.")


def wrap(text, face, width):
    lines = [""]
    for word in text.split():
        candidate = (lines[-1] + " " + word).strip()
        if lines[-1] and face.getlength(candidate) > width:
            lines.append(word)
        else:
            lines[-1] = candidate
    return lines


def render(clip, cues_path, output):
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=width,height:format=duration",
        "-of", "json", str(clip),
    ]))
    width = info["streams"][0]["width"]
    height = (width * 9 // 16) - info["streams"][0]["height"]
    duration = float(info["format"]["duration"])
    cues = json.loads(cues_path.read_text())
    if height < 96 or duration - cues[0]["start"] > 180:
        raise ValueError(f"Capture requires a 96px caption rail and at most 180 seconds ({height}px, {duration}s)")
    body, stage, small = font(34, True), font(22, True), font(13, True)
    with tempfile.TemporaryDirectory(dir=clip.parent) as tmp:
        work = Path(tmp)
        entries = ["ffconcat version 1.0"]
        for i, cue in enumerate(cues):
            plate = Image.new("RGB", (width, height), "#132239")
            draw = ImageDraw.Draw(plate)
            draw.rectangle((0, 0, width, 2), fill="#e9ad43")
            draw.text((34, 38), "ЦИФРОВОЙ МЕХАНИК", font=small, fill="#b7c4d5", anchor="lm")
            draw.text((33, 66), cue["stage"], font=stage, fill="#ffd47e", anchor="lm")
            draw.line((278, 23, 278, height - 21), fill="#4b5e71", width=1)
            lines = wrap(cue["text"], body, width - 346)
            if len(lines) > 2:
                raise ValueError(f"Caption too long: {cue['text']}")
            for j, line in enumerate(lines):
                y = height / 2 + 2 + (j - (len(lines) - 1) / 2) * 39
                draw.text((311, y), line, font=body, fill="#f7f6ef", anchor="lm")
            filename = f"cue-{i:02d}.png"
            plate.save(work / filename)
            end = cues[i + 1]["start"] if i + 1 < len(cues) else duration
            if end <= cue["start"]:
                raise ValueError("Caption timecodes exceed the recording")
            entries.extend([f"file '{filename}'", f"duration {end - cue['start']:.4f}"])
        entries.append(f"file '{filename}'")
        script = work / "rail.ffconcat"
        script.write_text("\n".join(entries) + "\n")
        staged = work / "deliverable.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-y", "-ss", str(cues[0]["start"]), "-i", str(clip), "-f", "concat", "-safe", "1",
            "-i", str(script), "-filter_complex", "[1:v]fps=25[rail];[0:v][rail]vstack=shortest=1[out]",
            "-map", "[out]", "-an", "-c:v", "libx264", "-crf", "18", "-preset", "fast",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(staged),
        ], check=True)
        # Available output paths may be on another filesystem.
        with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as temp:
            pending = Path(temp.name)
        try:
            shutil.copyfile(staged, pending)
            pending.chmod(0o644)
            pending.replace(output)
        finally:
            with suppress(FileNotFoundError):
                pending.unlink()


if __name__ == "__main__":
    render(*(Path(arg) for arg in sys.argv[1:]))
