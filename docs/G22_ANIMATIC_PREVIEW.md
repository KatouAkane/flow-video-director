# Local G22 animatic preview (bounded implementation)

This additive entry accepts a newly prepared, owner-held local input directory.
It does not submit provider work, use credits or produce an editing project.
No frozen A/B/C/D file is written or upgraded. The actual native editor import
and full-length G22 signoff are separate work.

## Inputs

Create g22_animatic_manifest.json with schema_version "flow-animatic-local/1",
universe/timing/dialogue (relative names of the existing Universe, C and D), cuts,
and files. The files map holds exactly their SHA-256s plus the three D references
(master, ASS, WebVTT) and every selected preview media. It does not hash itself.
The caller supplies the independently approved SHA-256 of the manifest bytes.
All paths are local to the supplied root; D media names are relative to D itself.
Only ranked sources belonging to the planned cuts are allowed.

Key cuts by the real cut_id. The item is the closed object {"kind":..., "path":...}.
Select one of the matching kinds:
- tier1_25d_puppet: tier1_local_puppet_video, actual local 24fps H.264 MP4;
- tier2_k1k2_flf2v: tier2_local_stage_lineart, local grayscale PNG;
- tier3_krita_sakuga: tier3_local_keyframe_sketch, local PNG.
A tier1 proxy must contain precisely the cut's frames starting at ordinal zero.
Its audio, if any, is discarded. Other tiers are clearly labelled held preview
substitutions, not finished animated material. Use only owner-approved captures.

## Actual actions

Run from the project on the authorized unprivileged Linux media runner:
    python3 -B skills/flow-director/scripts/g22_animatic.py plan --input-root ABSOLUTE_CAPTURE_ROOT --manifest-sha256 APPROVED_SHA
    python3 -B skills/flow-director/scripts/g22_animatic.py preview --input-root ABSOLUTE_CAPTURE_ROOT --manifest-sha256 APPROVED_SHA --out NEW_ABSOLUTE_RESULT_DIR

Plan mode validates Universe/C/D, exact 24fps cut order, declared references and
wire hashes. It does not claim that the large media have been opened. Preview
mode verifies the real media bytes and frame/sample clocks, composes an exact
640x360 24fps H.264/AAC board with top slate and one copy of the existing ducked
master, separately probes the output, and publishes once without overwrite.
It keeps the original master and ASS/VTT alongside the MP4 byte-for-byte.
The subtitles are retained as sidecars, not burned or a claimed embedded track.
No native listening/viewing, overlay legibility or cross-editor proof is stored.

The planner accepts up to 24 minutes; this proof profile bounds the actual CPU
preview to 90 seconds and the inherited capture/output budgets. It does not
claim a 30-second wall-clock limit, nor a 24-minute movie writer. Measure cold
and warm long work separately before making any such claim. On valid requests
that exceed this profile use a later explicitly verified streaming publisher;
do not relax the G18 publisher. Existing macOS/Windows publication is not used.

No five-track FCPXML/OTIO result is emitted. Delivering that requires separate
Puppet/FX transparency planes, actual G21 aligned BGM/dialogue stems, validation
against the official Apple 1.9 DTD, real OTIO readback and explicit editor tests.
The master appears once in the preview, never as two fabricated editable stems.
