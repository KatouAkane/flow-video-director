# G17 local cel photography

This lane reads the v1 character pack and dialogue master made by Bunko/Comfy
and MuseWish. It is local, offline, software H.264/AAC. No account, credit,
provider, model, or NVENC is involved.

From the Flow package, import scripts.anime_compositor after putting
skills/flow-director on the module path. An owner-facing host must capture
approved PNG/PCM/JSON bytes from the project before calling prepare_shot.
The character JSON and dialogue JSON are separate byte arguments. Use the
exact wire relative filenames as keys in the capture dict. Supply the opaque
background PNG separately, optional translucent foreground PNG, and the
optional cel style profile JSON. Paths in either wire are data, never opened.
For the stage's screen_quads.json, call pin_from_stage with the approved
surface ID and a text string. Pass the pin into prepare_shot, which rejects
a stage source canvas that does not match the background PNG. An explicit font byte
snapshot can provide Japanese or Chinese glyphs, and the bundled vector
font covers printable ASCII.

The prepared shot returns frame(i) (raw RGB8), pose(i) (per-character source
frame and mouth/eyes/breath), and the original approved subtitle bytes.
render_anime(shot) streams RGB through FFmpeg and returns an in-memory
Mp4Blob. Publication and native NTFS owner handling are separate
responsibilities; no final output path is supplied to this module.

- Input master: canonical RIFF, PCM16/24/32 little-endian, mono/stereo,
  16–48 kHz; output AAC clock is 48 kHz. The picture spans the ceiling of
  samples × 24 / sample_rate, and the original untrimmed audio is encoded.
- Per-role mouth tracks have exactly the 24 fps picture count. Actors
  hold each even frame for two exposures; an odd-frame movement can first
  appear on the following even frame (maximum causal delay 41.667 ms for
  transitions lasting at least two frames). A one-tick mouth pulse on an
  odd frame has no actor exposure. Camera interpolation remains 24 fps.
- Accept standard sRGB PNGs. Convert embedded ICC profiles before capture.
  Delta artwork can be the ROI size or exact-canvas with visible pixels
  confined to the declared ROI. Alpha ≤2 is cleared before filtering.
  Light-Wrap applies only inside the actor matte. Bokeh is aperture-disk
  blur on pre-multiplied pixels; photography warms the far plate with a
  broad screen blend. Corner pin texture is rasterized from font outlines,
  then projected through an inverse homography onto the registered plane
  before foreground occlusion.
- Cap: one shot of at most 24 s, at most three actors, and bounded raw
  capture and aggregate raster budgets. Episode timelines and subtitle
  burning are G22 responsibilities, not claimed here.

Run with Node-independent Python/NumPy/Pillow plus a trusted FFmpeg and
FFprobe on PATH:
    python -B -m unittest discover -s tests -p test_g17_anime_compositor.py -v

tests/g18_cut_001_fixture.py generates all illustration, 120 BPM score,
isolated synthesized vowel stem, and camera card data from code. Its local
control master and metadata are fixtures, not measured G16 loudness, a PSD
round-trip, four-repository acceptance, or a native listening result. For
G18 substitute actual upstream output bytes, count observed frames and PCM,
and review the rendered clip and approved mix from start to finish.
