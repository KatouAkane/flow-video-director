"""Code-generated G17/G18 inputs; no checked-in artwork, speech, video or music."""
from __future__ import annotations

from dataclasses import dataclass, field
from io import BytesIO
import json
import wave

import numpy as np
from PIL import Image, ImageDraw

from scripts.anime_compositor import EYES, MOUTHS

CUT_ID = "cut_001_clubroom_sunset"
RATE = 48_000
FPS = 24
DURATION = 4
SPEECH = ((16, 24, "half_a_e"), (28, 42, "open_a_o"), (56, 64, "half_a_e"))
CHARACTER = "synth_iris"
_STAGE_QUAD = ((147, 36), (296, 49), (284, 103), (154, 101))
_PANEL_TEXT = "SUNSET CLUB 18:30"


def encode(doc):
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _png(image):
    f = BytesIO()
    image.save(f, format="PNG")
    return f.getvalue()


def _wav(signal):
    raw = BytesIO()
    values = np.rint(np.clip(signal, -.999, .999) * 32767).astype("<i2")
    with wave.open(raw, "wb") as file:
        file.setnchannels(1 if values.ndim == 1 else values.shape[1])
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(values.tobytes())
    return raw.getvalue()


def _audio():
    t = np.arange(RATE * DURATION) / RATE
    u = t % .5  # exact 120 BPM transients
    click = np.sin(2*np.pi*68*u) * np.exp(-34*u)
    chord = .45*np.sin(2*np.pi*130.8128*t) + .35*np.sin(2*np.pi*164.8138*t) + .20*np.sin(2*np.pi*196*t)
    a = .56 + .44*np.clip((t - 1.98)/.04, 0, 1)
    bed = a * (.20 * click + .067 * chord) * np.clip(t/.02, 0, 1) * np.clip((DURATION-t)/.02, 0, 1)
    voice = np.zeros_like(t)
    states = np.full(FPS*DURATION, "closed", dtype="<U8")
    for start, stop, state in SPEECH:
        states[start:stop] = state
        i, j = (x * RATE // FPS for x in (start, stop))
        phrase = np.arange(j-i) / RATE
        envelope = np.minimum(np.clip(phrase/.018, 0, 1), np.clip(((j-i)/RATE-phrase)/.032, 0, 1))
        base = 158 + 12*np.sin(2*np.pi*2.3*phrase)
        phase = 2*np.pi*np.cumsum(base) / RATE
        center = 730 if state == "open_a_o" else 470
        vowel = np.zeros_like(phrase)
        # A synthetic voiced vowel, not a recording, cloned voice or transcript.
        for harmonic in range(1, 23):
            hz = harmonic * 158
            band = .3*np.exp(-.5*((hz-1500)/450)**2) + np.exp(-.5*((hz-center)/250)**2)
            vowel += band/harmonic**.7 * np.sin(harmonic*phase)
        voice[i:j] = (.19 if state == "open_a_o" else .125)*vowel*envelope
    return bed, voice, tuple(states.tolist())


@dataclass(frozen=True)
class Fixture:
    puppet_json: bytes = field(repr=False)
    dialogue_json: bytes = field(repr=False)
    captures: dict[str, bytes] = field(repr=False)
    background_png: bytes = field(repr=False)
    foreground_png: bytes = field(repr=False)
    screens_json: bytes = field(repr=False)
    text: str
    bgm_wav: bytes = field(repr=False)
    isolated_voice_wav: bytes = field(repr=False)
    size: tuple[int, int]


def make_fixture(scale=1):
    """Generated inputs. dialogue_json/captures contain a local control master.

    For actual cross-repo acceptance replace the control master/manifest with
    MuseWish output and replace puppet assets with Bunko output -> Comfy PSD ->
    independently decoded PSD layers. Never label this control as that proof.
    """
    if type(scale) is not int or not 1 <= scale <= 4:
        raise ValueError("Invalid fixture scale")
    size = (320*scale, 180*scale)

    def xy(points):
        return [(round(x*scale), round(y*scale)) for x, y in points]

    def box(values):
        return tuple(round(v*scale) for v in values)

    def polygon(draw, points, fill):
        draw.polygon(xy(points), fill=fill)

    bg = Image.new("RGB", size, (110, 104, 112))
    d = ImageDraw.Draw(bg)
    polygon(d, ((0, 0), (320, 0), (320, 23), (0, 49)), (206, 152, 133))
    polygon(d, ((0, 123), (320, 119), (320, 180), (0, 180)), (89, 62, 59))
    polygon(d, ((0, 36), (138, 14), (134, 111), (0, 143)), (63, 58, 73))
    polygon(d, ((4, 40), (132, 21), (128, 107), (4, 135)), (255, 185, 130))
    polygon(d, ((5, 83), (131, 66), (128, 110), (5, 134)), (183, 130, 128))
    polygon(d, ((8, 112), (42, 92), (59, 107), (100, 78), (127, 82), (127, 109), (6, 134)), (120, 99, 126))
    d.ellipse(box((14, 42, 51, 79)), fill=(255, 229, 156))
    for points in (((37, 37), (35, 128)), ((81, 29), (78, 117)), ((4, 87), (131, 68))):
        d.line(xy(points), fill=(66, 58, 74), width=3*scale)
    polygon(d, ((144, 34), (299, 47), (288, 107), (152, 105)), (57, 53, 56))
    polygon(d, _STAGE_QUAD, (46, 73, 64))
    polygon(d, ((159, 112), (267, 114), (266, 118), (159, 117)), (188, 120, 96))
    for points in (((7, 180), (103, 123)), ((108, 180), (162, 124)), ((218, 180), (215, 124)), ((317, 180), (268, 124))):
        d.line(xy(points), fill=(127, 85, 63), width=scale)

    fg = Image.new("RGBA", size)
    d = ImageDraw.Draw(fg)
    polygon(d, ((173, 165), (306, 144), (320, 151), (320, 180), (164, 180)), (70, 49, 55, 255))
    polygon(d, ((165, 173), (307, 150), (320, 158), (320, 163), (163, 180)), (155, 99, 78, 255))
    polygon(d, ((216, 161), (249, 153), (267, 158), (231, 167)), (229, 207, 168, 255))
    polygon(d, ((230, 166), (267, 157), (267, 161), (229, 170)), (109, 85, 99, 255))

    body = Image.new("RGBA", size)
    d = ImageDraw.Draw(body)
    # Synthetic silhouette with a closed fairing edge, no noisy brush shading.
    polygon(d, ((70, 149), (68, 101), (54, 66), (57, 42), (66, 34), (92, 28), (115, 39),
                (128, 63), (126, 105), (136, 150), (107, 162), (80, 159)), (42, 32, 55, 255))
    polygon(d, ((51, 180), (60, 127), (77, 112), (88, 111), (104, 110), (124, 119), (138, 137),
                (147, 180)), (41, 52, 75, 255))
    polygon(d, ((64, 129), (81, 116), (87, 113), (102, 113), (122, 122), (132, 138), (144, 180),
                (61, 180)), (69, 81, 108, 255))
    polygon(d, ((86, 101), (107, 101), (108, 122), (97, 133), (84, 121)), (204, 137, 118, 255))
    polygon(d, ((73, 62), (110, 54), (119, 69), (119, 89), (109, 101), (97, 110), (84, 108),
                (73, 97), (68, 82)), (245, 182, 148, 255))
    polygon(d, ((112, 72), (119, 69), (119, 89), (109, 101), (97, 110), (89, 109), (107, 95)), (216, 149, 131, 255))
    polygon(d, ((55, 63), (57, 42), (76, 31), (94, 29), (115, 41), (126, 63), (119, 81),
                (110, 61), (102, 51), (102, 60), (81, 68), (83, 58), (69, 73), (67, 99), (60, 95)),
            (55, 44, 72, 255))
    polygon(d, ((62, 48), (80, 37), (95, 35), (109, 42), (118, 58), (102, 47), (87, 46), (74, 55)), (103, 70, 101, 255))
    polygon(d, ((77, 120), (90, 120), (96, 134), (102, 120), (112, 117), (122, 123),
                (108, 145), (96, 137), (84, 146), (71, 127)), (215, 206, 184, 255))
    polygon(d, ((92, 135), (96, 131), (101, 137), (102, 157), (96, 162), (90, 157)), (133, 58, 71, 255))
    d.line(xy(((96, 81), (93, 86), (95, 87))), fill=(152, 86, 85, 255), width=scale)

    eye_box, mouth_box = box((74, 70, 117, 83)), box((84, 90, 108, 103))
    captures = {"puppet/body.png": _png(body)}
    eyes, mouths = {}, {}
    for mode, index in zip(EYES, range(3), strict=True):
        im = Image.new("RGBA", (43*scale, 13*scale))
        d = ImageDraw.Draw(im)
        for j in (1, 24):
            if index != 2:
                d.ellipse(box((j, 2+index*3, j+15, 10)), fill=(251, 232, 199, 255), outline=(73, 43, 56, 255), width=scale)
                d.ellipse(box((j+7, 3+index*3, j+12, 9)), fill=(88, 62, 55, 255))
            else:
                d.arc(box((j, 4, j+14, 10)), 10, 170, fill=(73, 43, 56, 255), width=2*scale)
        eyes[mode] = f"puppet/eye_{mode}.png"
        captures[eyes[mode]] = _png(im)
    for mode, index in zip(MOUTHS, range(3), strict=True):
        im = Image.new("RGBA", (24*scale, 13*scale))
        d = ImageDraw.Draw(im)
        if index == 0:
            d.arc(box((6, 1, 18, 8)), 10, 170, fill=(126, 54, 57, 255), width=scale)
        else:
            d.ellipse(box((7, 6-index*2, 17+index, 7+index*2)), fill=(125, 51, 66, 255))
            d.ellipse(box((10, 7, 17, 7+index)), fill=(223, 127, 117, 255))
        mouths[mode] = f"puppet/mouth_{mode}.png"
        captures[mouths[mode]] = _png(im)

    puppet = dict(schema_version="1.0", character_id=CHARACTER, canvas_size=list(size), height_cm=156.0,
                  head_pivot_xy=[96*scale, 70*scale], eye_roi=list(eye_box), mouth_roi=list(mouth_box),
                  body_base_rgba="puppet/body.png", eye_layers=eyes, mouth_layers=mouths)
    bed, voice, states = _audio()
    local_duck = np.interp(np.arange(len(bed)) / RATE,
                           [0, .57, 2.68, 3.0, DURATION], [1, .47, .47, 1, 1])
    rough = bed*local_duck + voice
    captures.update({
        "audio/control.wav": _wav(np.column_stack((rough, rough))),
        "audio/control.ass": b"[Script Info]\nScriptType: v4.00+\n",
        "audio/control.vtt": b"WEBVTT\n\n",
    })
    dialogue = dict(schema_version="1.0", fps=FPS, mixed_master_wav="audio/control.wav",
                    integrated_lufs=-19., true_peak_dbtp=-5.,
                    tracks={CHARACTER: {"mouth_track_24fps": list(states)}},
                    subtitles_ass="audio/control.ass", subtitles_vtt="audio/control.vtt")
    stage = dict(schema_version="1.0", canvas_size=list(size),
                 quads=[{"id": "blackboard", "points_xy": xy(_STAGE_QUAD)}])
    return Fixture(encode(puppet), encode(dialogue), captures, _png(bg), _png(fg), encode(stage), _PANEL_TEXT,
                   _wav(np.column_stack((bed, bed))), _wav(np.column_stack((voice, voice))), size)
