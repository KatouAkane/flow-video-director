# G22 local FCPXML 1.9 edit package

This is separate from the CPU animatic preview. The existing preview still
uses the ducked mastered mix once and keeps A-D and its manifest unchanged.
The edit exporter needs actual separate media. It does not create planes
from a flattened video, extract stems, call a provider, or publish partial
output when an input cannot be verified.

## Input

Use a private owned Linux input directory and a new output directory outside
that root. Supply the already-pinned animatic manifest and a second,
SHA-pinned manifest of this exact shape:

    {
      "schema_version": "flow-fcpxml-local/1",
      "animatic_manifest_sha256": "<sha256 of the existing animatic manifest>",
      "fps": 24,
      "duration_frames": 12,
      "stem_stage": "pre_master",
      "tracks": {
        "V1_BG": {"path": "sources/back.mp4", "sha256": "<sha256>"},
        "V2_Char": {"path": "sources/actors.mov", "sha256": "<sha256>"},
        "V3_FX": {"path": "sources/overlay.mov", "sha256": "<sha256>"},
        "A1_BGM_Ducked": {"path": "sources/music.wav", "sha256": "<sha256>"},
        "A2_Dialogue": {"path": "sources/dialogue.wav", "sha256": "<sha256>"}
      }
    }

The three video-only streams must have the same even geometry (32–1280
wide, 32–720 high) and exact constant 24 fps presentation timestamps.
BG is H.264/yuv420p; Char and FX are ProRes 4444 with real transparent
and visible pixels. The two stereo PCM16 WAVs share the original master
clock (24 kHz or 48 kHz), start at frame 0 and cover the entire edit.
They must have nonzero, distinct PCM, different from the mastered mix.
Their roles are asserted by the input manifest. Signal checks do not
certify dialogue content or guarantee a bit-exact sum matching the master.

The deliberately short exchange profile bounds each file to 18 MiB and
each decoded video to 512 MiB of RGBA; dimension, duration, owner and
aggregate capture bounds also apply. It rejects unqualified media without
downgrading to a fake five-track export.

    python3 -B skills/flow-director/scripts/g22_fcpxml.py \
      --input-root /path/to/inputs \
      --animatic-manifest-sha256 ANIMATIC_SHA256 \
      --tracks-manifest-sha256 EDIT_MEDIA_SHA256 \
      --out /path/to/new/edit

The output directory contains the five original media files, edit.fcpxml,
and fcpxml_report.json. The relative local media URIs remain usable when
the whole directory moves. The XML describes a primary background
storyline, connected actor/FX lanes +1/+2, and music/dialogue lanes -1/-2
with integer-frame cut boundaries expressed as rational seconds.
A Final Cut connected lane is not claimed to be a fixed track in every NLE.
The sequence editing audio rate is 48 kHz; original WAV bytes are preserved
at their actual 24 kHz or 48 kHz.

## Verification scope

The existing Ubuntu portable gate discovers tests/test_g22_fcpxml.py.
The real FFmpeg fixture builds independent H.264, two alpha ProRes videos
and two PCM16 tones. It reads back exact lane/source/timing topology and
media bytes, and refuses missing media, wrong hash/clock, opaque overlay,
master-as-stem, or output overwrite. It does not launch any native NLE.

For Apple DTD validation, supply the genuine standalone FCPXML 1.9 DTD
from a trusted Apple distribution or installed Final Cut through an
independently checked SHA, never an inferred or 1.10 schema. Place a copy
in the input root and add --dtd pinned_19.dtd --dtd-sha256 SHA256. With
xmllint on PATH, the exporter verifies the hash and 1.9 declaration and
validates offline before publishing. The receipt records the validated
caller-pinned DTD hash/exit, or not_run_no_pinned_dtd if not supplied.
To exercise that same path under the synthetic test, provide
FLOW_G22_FCPXML_DTD and FLOW_G22_FCPXML_DTD_SHA256 together plus xmllint.

See [Apple FCPXML reference](https://developer.apple.com/documentation/professional-video-applications/fcpxml-reference),
[relative original media URLs](https://developer.apple.com/documentation/professional-video-applications/media-rep),
[exact timing](https://developer.apple.com/documentation/professional-video-applications/timing-attributes),
and [Apple's DTD notes](https://developer.apple.com/documentation/professional-video-applications/document-type-definition).
DTD success is separate from real Final Cut, DaVinci Resolve, Premiere or
CapCut/剪映 import. Native import, layer presentation and media relink are
not verified. The package is not OTIO or FCP7 XMEML.
