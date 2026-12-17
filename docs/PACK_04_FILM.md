# Pack_04: owner-confirmed 1080p film

Use the existing **render-pv CLI**, not the silent preview button. The v1 plan,
Studio preview and its golden MP4 bytes remain video-only. Version 2 produces
a three-second H.264/yuv420p film with one AAC track. This is a bounded clip,
not a whole-song export, remote job, NVENC benchmark or provider request.

1. In a protected owner project, provision pv/plans, pv/approvals, pv/assets
   and an empty pv/output. Use ordinary owner files, not links. The plan at
   pv/plans/film.json follows [the v2 schema](../schemas/music_mv_pv_film.schema.json).
   Choose landscape_1080p60 (1920×1080, 180 frames) or portrait_1080p50
   (1080×1920, 150 frames). Keep all ten logical asset IDs distinct.
2. Each asset is pv/assets/ID.EXT. Bind book_back, book_cover, mouth_closed,
   mouth_half, mouth_open and eyes_closed as art_rgba8, and subject_matte as
   matte_rgba8 (EXT rgba8: big-endian u16 width and height, then straight RGBA8,
   1–256 px per side). Use the same framing for all four face variants.
   Bind beat_grid as native_grid (EXT json, MuseWish/beat-grid/1 with 3000 ms
   duration, timed words and optional impact_peaks_ms). Redundant section beats
   must match flat beats. The screen-space glow lasts three frames from the
   first frame at or after an impact. The installed camera supplies wiggle.
3. Use ID bgm_master for bgm_master.wav (role bgm_master_pcm16, canonical
   PCM16) and vocal_dry for vocal_dry.wav (role vocal_dry_wav, PCM16 or
   MuseWish IEEE float32 with fact and optional PEAK). Mono or stereo, matching
   16/22.05/24/32/44.1/48 kHz and frame count. Supply exactly three seconds or
   the matching MuseWish 350 ms release tail on **both** files. Only the master
   is heard. The dry track drives closed/half/open faces with an independent
   blink. Authorize source bytes including headers and tails, not decoded PCM.
4. Independently review these bytes. Write pv/approvals/film.json with schema
   Flow/MusicMvPvAssets/1, project_id, project_revision, plan_sha256 (the exact
   plan bytes) and assets (ten objects: asset_id, role, byte_length, sha256).
   Total capture limit: 3 MiB. Do not put the authorization in the plan.
5. With Pillow, NumPy and local FFmpeg/ffprobe (libx264 and AAC), run:

~~~text
python -B skills/flow-director/scripts/director_cli.py render-pv --project-dir ABSOLUTE_OWNER_PROJECT --pv-plan film --review
python -B skills/flow-director/scripts/director_cli.py render-pv --project-dir ABSOLUTE_OWNER_PROJECT --pv-plan film --approve-snapshot REVIEWED_SHA256
~~~

The first command checks the declaration only. After verifying its profile,
audio policy and snapshot, supply the exact returned snapshot_sha256 to the
second. The owner transaction checks every capture before rendering and again
before publication. A changed input or failed codec/probe publishes nothing.
Use an owner-only project on Linux or fixed local NTFS. Windows requires the
current account to own the project and its inputs; only the owner, SYSTEM
and administrators may have modifying access. Use the real long path, not a
shortcut, junction, symlink, alternate stream, network share or 8.3 alias.
Windows reports durability_confirmed=false after a successful no-replace
publish because directory crash durability is not asserted. This is not a
publication failure: inspect existing output; do not confirm again.

The returned output_directory contains preview.mp4 (<8 MiB), lyrics.srt and
preview.json. A second confirmation cannot replace an existing directory.
See [the synthetic two-profile regression](../tests/test_g12_pv_film.py) for
byte-level fixtures and encoded-frame/audio checks.
