# G18 Flow acceptance: cut_001_clubroom_sunset

Candidate procedures only. An `audit` success is input verification, not a
render pass. A render pass is not a complete audiovisual review or permission
to seal G18. This packet has not been executed.

## Use artifacts from the actual implementations

Keep the complete private evidence tree outside all four checkouts. The root
must be owned by the running unprivileged Linux user and have no links or
writable-by-others children. Case variants, aliases, junctions and external
paths are not substitutions. Run the actual producer commands after verifying
the listed public shadow branches' exact current 40-character HEADs against
the agreed bases. Use only the authorized code-generated artwork and speech.

1. Run this Flow entry point's `plates --out ABSOLUTE_INPUT_ROOT/flow` to create
   `stage_depth.png`, `stage_lineart.png`, `screen_quads.json`, `background.png`
   and `foreground.png`. This is the real CPU stage, using a skewed clubroom
   camera, not handwritten corner coordinates. Background and foreground are
   original RGBA8 artwork derived from that projection.
2. Place the actual Bunko A/B output (including all seven PNGs, relative to
   B) under `bunko/`. Include the independently reproduced original legacy
   3352-byte Iris oracle as `bunko/iris.csrecipe.json`; use the exporter and
   fixed timestamp normalization in Bunko `tests/test_bunko_integrations.py:38–59`.
   Do not substitute the new K1/K2 recipes for the legacy oracle.
3. In the verified Comfy checkout, use the real PSD bridge:
   `node scripts/g18-psd-bridge.mjs BUNKO_B BUNKO_A FLOW_BG FLOW_FG ABSOLUTE_INPUT_ROOT/comfy`.
   Preserve the original emitted PSD, its snapshot JSON, both A/B manifests,
   all nine decoded role PNGs, and the separate cel contour guide. Nine
   photographed roles include all three eye and all three mouth states; the
   generic eight-layer codec regression is separate.
4. In the verified MuseWish checkout, use its actual runtime wrapper:
   `python3 -B scripts/produce_g18_audio_evidence.py --out-dir ABSOLUTE_INPUT_ROOT/muse`.
   It runs the real ingest and mix CLI with synthetic reference and voices.
   Retain its C/D manifests, D WAV/ASS/VTT, `audio_evidence.json` and the three
   hashed synthetic input WAVs. Do not replace any with hand-written fixtures.

The coordinator only writes `g18_input_receipt.json` from a recorded execution
after resolving all four exact HEADs and observing each producer exit 0.
Receipt keys: `schema_version:"1.0"`, `cut_id:"cut_001_clubroom_sunset"`,
`synthetic_only:true`, `upstream` with keys `bunko/comfy/muse/flow`, each
containing `repository/base_sha/head_sha/branch/native_cli_exit`, and `files`
mapping only consumed artifact-root-relative paths to their SHA-256. `files`
excludes the receipt itself. The observation log and independently approved
receipt hash are the external provenance witness; this CLI does not query Git
or certify that an arbitrary receipt author ran anything.

## Audit, render and recheck

```text
python3 -B skills/flow-director/scripts/g18_cut_acceptance.py audit --inputs ABSOLUTE_INPUT_ROOT --receipt-sha256 APPROVED_RECEIPT_SHA256
python3 -B skills/flow-director/scripts/g18_cut_acceptance.py render --inputs ABSOLUTE_INPUT_ROOT --receipt-sha256 APPROVED_RECEIPT_SHA256 --out NEW_ABSOLUTE_OUTPUT_DIR
```

- Exit 0 from `audit`: exact upstream manifest/index bindings, no recognized
  missing or extra capture, PSD framing and separately decoded pixels match
  Bunko/Flow input, standard 24 fps C clock, exact 12-second 24 kHz PCM16 stereo
  and D lip tracks, valid sequential odd/even poses. It creates no film.
- Exit 0 from `render`: real G17 `prepare_shot` and `render_anime`, native
  full-size 1280×720 × 288 frame H.264 AAC MP4 plus ASS/VTT and
  `g18_cut_evidence.json`. G17 FFprobe checks exact PTS and stream count. Output
  publication is same-parent native no-replace and recomputes root/leaf
  identity immediately before publishing; output names are fixed.
- Exit 2: invalid CLI invocation. Exit 3: unapproved, mismatched or invalid
  inputs. Exit 4: stage or renderer error. Exit 5: caller/platform lacks the
  proven unprivileged Linux descriptor/atomic publishing boundary. Exit 6:
  output/path I/O problem or durability unconfirmed after a completed rename.
  In the last case do not retry blindly; inspect the existing output.
- Negative checks: incorrect receipt SHA; duplicate JSON keys; unsupported
  override flags; altered asset hash, timing, source/actor or incomplete PSD;
  symlink or changed capture; or already-existing output directory. Failed
  input preflight cannot enter the encoder and cannot publish. The small
  defensive unit tests are not a substitute for running these commands.
- PSD native screen blending is preserved unchanged in the PSD. The Flow
  compositor consumes that same foreground as an alpha plate and independently
  applies environmental Light-Wrap to the actor. This is not a claim that
  original PSD and composed video use identical compositing operators.

## Human/native review still pending

Keep the two complete playback passes, using the exact output MP4 and the
actual MuseWish ducked WAV, as `staged_not_run` until observed. Note timestamps
for continuous parallax over held actor exposures, mouth vs speech (odd
transitions move to the next even exposure, at most 1/24 second), clean
Light-Wrap, at least two seconds of readable blackboard, and ducking
transition pops. If anything fails, correct it on an unsealed candidate and
rerender, then review the entire material again. No screenshot, still frame,
probe, hash or asserted source-metric value stands in for listening or viewing.
No real Windows 11, RTX 5070, NVENC, Krita or paid service was verified by this
packet. Run the separate native filesystem and playback checks before labeling
the cut a production or sealed G18 deliverable.
