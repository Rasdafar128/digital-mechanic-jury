"""Edit a silent, open-captioned jury pitch from a real capture.cjs session."""

import argparse
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import subprocess
import tempfile

import cv2
from PIL import Image, ImageDraw, ImageFont


W, H, FPS = 1280, 960, 25
PAPER, INK = "#f3eddb", "#101f2c"
GHOST, GRAPHITE = "#a9b9c0", "#495852"
MINT = "#83dfb5"
FRAME = (50, 115, 1230, 631)
ROOT = Path(__file__).resolve().parents[1]
REFERENCE_TAKE = "fef3d2ad957922a9bb9aac2df7c57215c1820c60"
REFERENCE_SHA256 = "b529e1a1141dce5f4e12503cda18cdacdc08e51d587e108498e4e5cb975a67fb"
# Playwright event timestamps from the 1440×900 session archived in that release.
# The later continuous film has its own aspect ratio, sequence, and credits.
REFERENCE_MARKS = {
    "Сигнал по машине автопарка": 0.184,
    "Тепловой зазор по руководству": 5.283,
    "Порядок проверки": 13.233,
    "Приоритет и качество записи": 16.633,
    "Квитанция ТОиР": 20.800,
    "Сбой акустической проверки": 30.632,
    "Несовместимый результат ML": 35.432,
    "История приоритетной машины": 40.049,
}


@dataclass(frozen=True)
class Shot:
    chapter: str
    seconds: float
    heading: str
    caption: tuple
    context: str
    dark: bool = False
    # Offsets from an event logged by Playwright, then start/end crop in the
    # 1440×900 reference viewport: centre X, centre Y and horizontal span.
    clip: tuple = ()
    camera: tuple = ()
    metric: tuple = ()


CUT = (
    Shot(
        "title",
        3.6,
        "Цифровой механик",
        ("От записи двигателя до заявки на ремонт.",),
        "ИИКузница",
    ),
    Shot(
        "Сигнал по машине автопарка",
        4.0,
        "Акустическая проверка",
        ("Стук в клапанном механизме.", "Уверенность ML — 53%, в записи есть помехи."),
        "ЯМЗ-536  /  S-0063",
        clip=(0, 1.38),
        camera=((592, 437, 1170), (418, 431, 720)),
    ),
    Shot(
        "Тепловой зазор по руководству",
        4.8,
        "Вопрос по двигателю",
        ("Какой зазор у клапанов ЯМЗ-536?", "Механик задаёт вопрос прямо в разборе."),
        "ЯМЗ-536  /  ДИАЛОГ",
        True,
        (-2.60, 1.80),
        ((900, 408, 1020), (878, 465, 845)),
    ),
    Shot(
        "Тепловой зазор по руководству",
        4.8,
        "Страница руководства",
        ("На впуске — 0,30–0,40 мм.", "Норму можно сверить с цитатой из руководства."),
        "536.3902150 РЭ  /  2016",
        clip=(3.1, 6.05),
        camera=((724, 434, 920), (664, 505, 445)),
        metric=("173", "ЛИСТ PDF", "ЯМЗ-536"),
    ),
    Shot(
        "Порядок проверки",
        4.6,
        "Инструкция",
        ("Проверки берём из руководства.", "Из инструкции сразу открывается черновик."),
        "ЯМЗ-536  /  S-0063",
        clip=(-0.25, 3.4),
        camera=((719, 420, 940), (728, 606, 650)),
    ),
    Shot(
        "Приоритет и качество записи",
        4.8,
        "Подтверждение механика",
        ("Приоритет выбирает механик.", "Он отдельно подтверждает, что учёл помехи."),
        "ТОиР  /  ЧЕРНОВИК",
        True,
        (0, 3.96),
        ((489, 649, 795), (380, 735, 605)),
    ),
    Shot(
        "Квитанция ТОиР",
        3.8,
        "Регистрация заявки",
        ("ТОиР приняла заявку.", "Квитанция сохраняется вместе с разбором."),
        "ТОиР  /  КВИТАНЦИЯ",
        True,
        (-0.37, 2.36),
        ((384, 686, 650), (278, 746, 440)),
    ),
    Shot(
        "Сбой акустической проверки",
        4.1,
        "Качество сигнала",
        ("Если запись плохая, нужна новая.", "Механик видит, как повторить проверку."),
        "ЯМЗ-236М2  /  S-0003",
        clip=(-0.65, 2.45),
        camera=((599, 404, 1160), (436, 466, 748)),
    ),
    Shot(
        "Несовместимый результат ML",
        4.5,
        "Сверка с двигателем",
        (
            "Дизельный код на бензиновом моторе?",
            "До сверки данных заявка заблокирована.",
        ),
        "ЗМЗ-5234.10  /  S-0132",
        True,
        (-0.76, 2.5),
        ((574, 448, 1080), (443, 469, 771)),
    ),
    Shot(
        "История приоритетной машины",
        3.8,
        "История автопарка",
        (
            "Кого проверить в первую очередь?",
            "Главный механик видит историю машины в карантине.",
        ),
        "АВТОПАРК  /  ИСТОРИЯ",
        clip=(-1.43, 2.0),
        camera=((725, 396, 1125), (718, 357, 657)),
    ),
    Shot(
        "pilot",
        5.4,
        "Гипотеза для пилота",
        ("20 → 11 мин на разбор.", "Замерим время от отчёта до подтверждённой заявки."),
        "Цифровой механик",
        True,
    ),
)


@lru_cache(maxsize=80)
def font(size, role="body"):
    # PT Sans and its condensed Cyrillic companion share native letterforms.
    root = Path("/System/Library/Fonts")
    if role == "mono":
        choices = [
            (root / "Menlo.ttc", 0),
            ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 0),
        ]
    else:
        choices = [
            (
                root / "Supplemental/PTSans.ttc",
                {"display": 2, "strong": 7, "body": 0}[role],
            ),
            (
                "/usr/share/fonts/truetype/dejavu/DejaVuSans"
                + ("" if role == "body" else "-Bold")
                + ".ttf",
                0,
            ),
        ]
    file, index = next((name, i) for name, i in choices if Path(name).is_file())
    return ImageFont.truetype(str(file), size, index=index)


def words(draw, x, y, label, size, color, role="body", anchor="lt", width=None):
    while width and draw.textlength(label, font=font(size, role)) > width:
        size -= 1
    draw.text((int(x), int(y)), label, font=font(size, role), fill=color, anchor=anchor)


def ease(value):
    u = min(1, max(0, value))
    return u * u * (3 - 2 * u)


@lru_cache(maxsize=2)
def stock(dark):
    im = Image.new("RGB", (W, H), INK if dark else PAPER)
    d = ImageDraw.Draw(im)
    # Engraved registration marks align the screen, captions, and the progress ruler.
    thin = "#2a3b47" if dark else "#d7d2c0"
    for x in (26, W - 27):
        for y in (91, 652, 898):
            d.line((x - 5, y, x + 5, y), fill=thin)
            d.line((x, y - 5, x, y + 5), fill=thin)
    d.line((50, 87, 1230, 87), fill=thin, width=2)
    for x in range(50, 1231, 10):
        d.line((x, 907, x, 912 if (x - 50) % 50 else 919), fill=thin)
    return im


def top(draw, shot, elapsed, opening=False):
    fg = PAPER if shot.dark else INK
    accent = MINT if shot.dark else "#b65326"
    # The three bars form a signal mark; numbers on the right are film time.
    for i, h in enumerate((12, 26, 18)):
        draw.rounded_rectangle(
            (51 + 8 * i, 52 - h // 2, 55 + 8 * i, 52 + h // 2), radius=2, fill=accent
        )
    words(
        draw,
        90,
        39,
        "ЦИФРОВОЙ МЕХАНИК" if not opening else "ИИКУЗНИЦА",
        26,
        fg,
        "strong",
    )
    words(
        draw,
        1230,
        44,
        f"{int(elapsed) // 60:02d} : {int(elapsed) % 60:02d}",
        22,
        fg,
        "mono",
        "rt",
    )


def ruler(draw, elapsed, total, dark):
    x = round(50 + 1180 * elapsed / total)
    tint = MINT if dark else "#b65326"
    draw.rectangle((50, 903, x, 905), fill=tint)
    if x > 51:
        draw.polygon(((x - 5, 895), (x + 5, 895), (x, 902)), fill=tint)


def valve(d, cx, cy, t):
    """Animated section of a poppet valve, spring and rocker on drafting paper."""
    hair, shade, metal = "#a9aaa0", "#d4d2c1", "#263f47"
    for x in range(cx - 180, cx + 201, 25):
        for y in range(cy - 260, cy + 272, 25):
            d.point((x, y), fill=hair)
    d.line((cx, cy - 256, cx, cy + 267), fill=hair, width=2)
    lift = round(11 * math.sin(t * 2.65))
    # Sectioned head, guides and tapered seats.
    for side in (-1, 1):
        face = [
            (cx + side * 23, cy - 21),
            (cx + side * 149, cy - 21),
            (cx + side * 149, cy + 160),
            (cx + side * 84, cy + 160),
            (cx + side * 38, cy + 121),
            (cx + side * 23, cy + 121),
        ]
        d.polygon(face, fill=shade, outline=metal, width=4)
        for k in range(6):
            x = cx + side * (43 + k * 15)
            d.line((x, cy + 22, x + side * 13, cy + 6), fill=hair, width=2)
    d.rounded_rectangle(
        (cx - 10, cy - 168 + lift, cx + 10, cy + 137 + lift), radius=5, fill=metal
    )
    d.polygon(
        (
            (cx - 9, cy + 114 + lift),
            (cx + 9, cy + 114 + lift),
            (cx + 71, cy + 158 + lift),
            (cx + 71, cy + 166 + lift),
            (cx - 71, cy + 166 + lift),
            (cx - 71, cy + 158 + lift),
        ),
        fill=metal,
    )
    # Nine half-turns remain attached as the valve moves.
    upper, lower = cy - 139 + lift, cy - 28
    points = [
        (cx + 42 * (-1) ** n, round(upper + (lower - upper) * n / 9)) for n in range(10)
    ]
    d.line(points, fill=metal, width=8, joint="curve")
    d.rounded_rectangle((cx - 51, upper - 9, cx + 50, upper + 1), radius=3, fill=metal)
    d.line(
        (cx - 108, cy - 191, cx - 65, cy - 180, cx + 15, cy - 164 + lift),
        fill=metal,
        width=17,
        joint="curve",
    )
    d.ellipse(
        (cx - 75, cy - 190, cx - 55, cy - 170), fill=PAPER, outline=metal, width=4
    )
    d.line(
        (cx + 90, cy + 162 + lift, cx + 175, cy + 162 + lift), fill="#b65326", width=3
    )
    d.line((cx + 149, cy + 134, cx + 149, cy + 193), fill="#b65326", width=2)


def title(shot, pos, elapsed, total):
    im = stock(False).copy()
    d = ImageDraw.Draw(im)
    top(d, shot, elapsed, True)
    d.rectangle((813, 119, 1229, 852), outline="#b7b8ac", width=2)
    words(d, 839, 153, "КЛАПАННЫЙ МЕХАНИЗМ", 22, GRAPHITE, "mono")
    valve(d, 1023, 510, pos)
    words(d, 839, 795, "ЯМЗ-536", 25, GRAPHITE, "mono")
    words(d, 57, 175, "РАЗБОР ПРОВЕРКИ ДВИГАТЕЛЯ", 25, "#97451f", "mono")
    shift = 16 * (1 - ease(pos / 0.52))
    words(d, 47, 278 + shift, "Цифровой", 145, INK, "display", width=745)
    words(d, 47, 425 + shift, "механик", 145, INK, "display")
    words(d, 56, 630, "От записи двигателя", 55, INK, "strong")
    words(d, 56, 695, "до заявки на ремонт.", 55, INK, "strong")
    ruler(d, elapsed, total, False)
    return im


def pilot(shot, pos, elapsed, total):
    im = stock(True).copy()
    d = ImageDraw.Draw(im)
    top(d, shot, elapsed)
    words(d, 55, 151, "ГИПОТЕЗА ДЛЯ ПИЛОТА", 31, MINT, "mono")
    words(d, 46, 240, "20", 187, PAPER, "display")
    words(d, 409, 240, "11", 187, MINT, "display")
    words(d, 623, 319, "мин на разбор", 70, MINT, "strong")
    d.line((258, 318, 351, 318), fill=MINT, width=8)
    d.line((330, 297, 351, 318, 330, 339), fill=MINT, width=8, joint="curve")
    words(d, 55, 444, "вручную", 35, GHOST)
    words(d, 415, 444, "с помощником", 35, GHOST)
    d.line((55, 538, 1224, 538), fill="#3e5260", width=2)
    words(d, 55, 596, "Замерим время от отчёта", 60, PAPER, "strong")
    words(d, 55, 668, "до подтверждённой заявки.", 60, PAPER, "strong")
    words(d, 57, 809, "Проект представляет Михаил Вершинин", 35, MINT)
    ruler(d, elapsed, total, True)
    return im


def camera_image(frame, rect, start, end, progress):
    left, top_, right, bottom = rect
    width, height = right - left, bottom - top_
    u = ease(progress)
    cx, cy, span = (a + (b - a) * u for a, b in zip(start, end))
    # Coordinates authored against the capture viewport; tolerate resized exports.
    fh, fw = frame.shape[:2]
    sx, sy = fw / 1440, fh / 900
    crop_w = min(fw, span * sx)
    crop_h = min(fh, crop_w * height / width)
    x = min(max(0, cx * sx - crop_w / 2), fw - crop_w)
    y = min(max(0, cy * sy - crop_h / 2), fh - crop_h)
    part = frame[round(y) : round(y + crop_h), round(x) : round(x + crop_w)]
    rgb = cv2.cvtColor(
        cv2.resize(part, (width, height), interpolation=cv2.INTER_CUBIC),
        cv2.COLOR_BGR2RGB,
    )
    return Image.fromarray(rgb)


def screen(shot, frame, pos, elapsed, total):
    im = stock(shot.dark).copy()
    d = ImageDraw.Draw(im)
    top(d, shot, elapsed)
    accent = MINT if shot.dark else "#9d4824"
    fg = PAPER if shot.dark else INK
    receipt = shot.chapter == "Квитанция ТОиР"
    rect = (
        (50, 115, 850, 631)
        if receipt
        else (427, 115, 1230, 631)
        if shot.metric
        else FRAME
    )
    im.paste(camera_image(frame, rect, *shot.camera, pos / shot.seconds), rect[:2])
    d.rectangle(rect, outline="#697974", width=2)
    if shot.metric:
        val, label, model = shot.metric
        d.rectangle((50, 115, 409, 631), fill=INK)
        words(d, 76, 180, label, 33, MINT, "mono")
        words(d, 70, 278, val, 156, PAPER, "display")
        words(d, 78, 546, model, 33, GHOST, "mono")
    if receipt:
        d.rectangle((870, 115, 1230, 631), fill="#173e37")
        words(d, 899, 174, "ПОЛУЧАТЕЛЬ", 25, MINT, "mono")
        words(d, 895, 237, "ТОиР", 100, PAPER, "display")
        words(d, 899, 363, "Учебная система", 31, PAPER, "body")
        if pos > 0.7:
            # A separate editorial stamp appears after the real receipt arrives.
            lift = round(11 * (1 - ease((pos - 0.7) / 0.22)))
            d.rounded_rectangle(
                (896, 464 + lift, 1202, 548 + lift), radius=3, outline=MINT, width=3
            )
            d.line(
                (916, 508 + lift, 926, 518 + lift, 945, 490 + lift),
                fill=MINT,
                width=5,
                joint="curve",
            )
            words(d, 963, 488 + lift, "ПРИНЯТО", 40, MINT, "strong")
    # Tiny crop marks leave screen pixels untouched. The full caption is burned in.
    for x, y, signx, signy in [(rect[0], rect[1], 1, 1), (rect[2], rect[3], -1, -1)]:
        d.line(
            (x + signx * 25, y, x, y, x, y + signy * 21),
            width=4,
            fill=("#e38a4e" if not shot.dark else MINT),
        )
    words(d, 54, 671, shot.heading.upper(), 24, accent, "mono")
    words(
        d, 1228, 671, shot.context, 22, GHOST if shot.dark else GRAPHITE, "mono", "rt"
    )
    words(d, 49, 727, shot.caption[0], 62, fg, "display", width=1178)
    words(d, 53, 810, shot.caption[1], 42, fg, "body", width=1174)
    ruler(d, elapsed, total, shot.dark)
    return im


def stamp(frames):
    ms = round(frames * 1000 / FPS)
    m, rest = divmod(ms, 60000)
    s, frac = divmod(rest, 1000)
    return f"{m // 60:02}:{m % 60:02}:{s:02}.{frac:03}"


def clips_for_edit(story, temp):
    if story:
        return {
            s["heading"]: (story.parent / s["capture"], s["start"])
            for s in json.loads(story.read_text())
            if "capture" in s
        }
    take = temp / "source.mp4"
    with take.open("wb") as target:
        subprocess.run(
            ["git", "-C", str(ROOT), "cat-file", "blob", REFERENCE_TAKE],
            stdout=target,
            check=True,
        )
    if hashlib.sha256(take.read_bytes()).hexdigest() != REFERENCE_SHA256:
        raise ValueError("Контрольная сумма исходной записи не совпадает с выпуском.")
    return {chapter: (take, start) for chapter, start in REFERENCE_MARKS.items()}


def render(story, output):
    if output.resolve() == (ROOT / "demo/demo.mp4").resolve():
        raise ValueError(
            "Выберите отдельный файл питча. demo/demo.mp4 используется для непрерывной записи."
        )
    counts = [round(shot.seconds * FPS) for shot in CUT]
    frames_total = sum(counts)
    elapsed = 0
    cues = ["WEBVTT\n"]
    with tempfile.TemporaryDirectory(dir=output.parent) as work:
        clips = clips_for_edit(story, Path(work))
        dest = Path(work) / "pitch.mp4"
        args = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{W}x{H}",
            "-r",
            str(FPS),
            "-i",
            "-",
            "-map",
            "0:v:0",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "17",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-metadata",
            "title=Цифровой механик",
            "-metadata",
            "language=rus",
            str(dest),
        ]
        proc = subprocess.Popen(args, stdin=subprocess.PIPE)
        try:
            for shot, n in zip(CUT, counts):
                cap = None
                if shot.clip:
                    media, event = clips[shot.chapter]
                    cap = cv2.VideoCapture(str(media))
                    if not cap.isOpened():
                        raise ValueError(f"Не удалось открыть {media}")
                    if (
                        cap.get(cv2.CAP_PROP_FRAME_WIDTH),
                        cap.get(cv2.CAP_PROP_FRAME_HEIGHT),
                    ) != (1440, 900):
                        raise ValueError(
                            "Для этого монтажа требуется дубль с исходным кадром 1440 × 900."
                        )
                    srcfps = cap.get(cv2.CAP_PROP_FPS)
                    last = -1
                    frame = None
                    first = max(0, event + shot.clip[0])
                    cap.set(cv2.CAP_PROP_POS_MSEC, 1000 * first)
                cue = (
                    [shot.heading, *shot.caption]
                    if shot.chapter == "title"
                    else [
                        "Гипотеза для пилота.",
                        *shot.caption,
                        "Проект представляет Михаил Вершинин.",
                    ]
                    if shot.chapter == "pilot"
                    else shot.caption
                )
                cues.append(
                    f"{stamp(elapsed)} --> {stamp(elapsed + n)}\n"
                    + "\n".join(cue)
                    + "\n"
                )
                try:
                    for i in range(n):
                        pos = i / FPS
                        absolute = (elapsed + i) / FPS
                        total = frames_total / FPS
                        if cap is None:
                            out = (title if shot.chapter == "title" else pilot)(
                                shot, pos, absolute, total
                            )
                        else:
                            u = i / max(1, n - 1)
                            target = round((shot.clip[1] - shot.clip[0]) * u * srcfps)
                            while last < target:
                                ok, f = cap.read()
                                if not ok:
                                    raise ValueError(
                                        f"Запись закончилась на этапе «{shot.chapter}»"
                                    )
                                frame = f
                                last += 1
                            out = screen(shot, frame, pos, absolute, total)
                        proc.stdin.write(out.tobytes())
                finally:
                    if cap is not None:
                        cap.release()
                elapsed += n
        finally:
            proc.stdin.close()
            result = proc.wait()
        if result:
            raise RuntimeError(f"Ошибка FFmpeg {result}")
        dest.replace(output)
    output.with_suffix(".ru.vtt").write_text("\n".join(cues), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "story",
        type=Path,
        nargs="?",
        help="Метки исходного дубля 1440 × 900; по умолчанию используется запись из истории Git.",
    )
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    render(args.story, args.output)
