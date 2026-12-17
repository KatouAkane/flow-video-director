"""G18 defensive checks. No test substitutes these unit inputs for a four-repo run."""
from contextlib import nullcontext
import hashlib
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import support
from scripts import g18_acceptance_io as io, g18_cut_acceptance as cut


class _InputBytes:
    """Only exercises receipt grammar and file-byte binding, never acceptance."""
    def __init__(self, data):
        self.data = data

    def capture(self, path, cap):
        return self.data[path][:cap + 1]


class G18AuditTests(unittest.TestCase):
    def evidence(self, upstream=None, files=None):
        heads = {
            key: {"repository": "KatouAkane/" + repo, "base_sha": base, "branch": branch,
                  "head_sha": "a" * 40, "native_cli_exit": 0}
            for key, (repo, base, branch) in cut.BASES.items()
        }
        rows = {f"bunko/unit-{i}.bin": io.digest(b"unit") for i in range(26)}
        path = next(iter(rows))
        doc = cut.stable({"cut_id": cut.CUT, "schema_version": "1.0", "synthetic_only": True,
                          "upstream": heads if upstream is None else upstream(heads),
                          "files": rows if files is None else files(rows)})
        return _InputBytes({cut.HERE: doc, path: b"unit"}), io.digest(doc), path

    def test_receipt_is_not_an_escape_or_source_success_override(self):
        reader, approved, path = self.evidence()
        parts = cut.ApprovedInputs(reader, approved)
        self.assertEqual(parts.get(path, 16), b"unit")
        with self.assertRaisesRegex(io.EvidenceError, "g18_unused_or_missing_capture"):
            parts.close_set()
        reader.data[path] = b"different"
        with self.assertRaisesRegex(io.EvidenceError, "g18_asset_hash_changed"):
            parts.get(path, 16)
        with self.assertRaisesRegex(io.EvidenceError, "g18_receipt_changed"):
            cut.ApprovedInputs(reader, "f" * 64)
        for marker in (False, None, 1):
            def edit(records):
                records["muse"]["native_cli_exit"] = marker
                return records
            reader, approved, _ = self.evidence(upstream=edit)
            with self.assertRaisesRegex(io.EvidenceError, "g18_upstream_not_executed"):
                cut.ApprovedInputs(reader, approved)
        for invalid in ("a" * 64, "A" * 40, cut.BASES["flow"][1], None):
            def edit_pin(records):
                records["flow"]["head_sha"] = invalid
                return records
            reader, approved, _ = self.evidence(upstream=edit_pin)
            with self.subTest(head=invalid), self.assertRaisesRegex(io.EvidenceError, "g18_upstream_not_executed"):
                cut.ApprovedInputs(reader, approved)
        for relative in ("../reference.png", "a//b.png", "layers/stem.png.", "layers/CON.png", "muse\\audio.wav"):
            with self.subTest(relative=relative), self.assertRaisesRegex(io.EvidenceError, "g18_path"):
                io.relative(relative)
        reader, approved, _ = self.evidence(files=lambda rows: rows | {"BUNKO/UNIT-0.BIN": rows["bunko/unit-0.bin"]})
        with self.assertRaisesRegex(io.EvidenceError, "g18_alias"):
            cut.ApprovedInputs(reader, approved)

    def test_clock_contract_is_closed_and_has_no_implied_twenty_four_fps(self):
        data = {"schema_version": "1.0", "fps": 24, "duration_sec": 12.0, "bpm": 128.0,
                "beat_frames_24fps": [0, 11, 23, 34], "recommended_cut_frames_24fps": [0, 96],
                "section_markers": [{"label": "intro", "sec": 0, "frame_24fps": 0},
                                    {"label": "outro", "sec": 8, "frame_24fps": 192}]}
        self.assertEqual(cut.verify_timing(cut.stable(data)), data)
        for changed in ({"fps": 12}, {"bpm": 10**180}, {"duration_sec": 8},
                        {"recommended_cut_frames_24fps": [0, 288]},
                        {"beat_frames_24fps": [0, 11, 11, 23]},
                        {"section_markers": [{"label": "intro", "sec": 0.25, "frame_24fps": 0}]},
                        {"other_schema": True}):
            with self.subTest(change=next(iter(changed))), \
                    self.assertRaisesRegex(io.EvidenceError, "g18_bad_timing_clock"):
                cut.verify_timing(cut.stable(data | changed))
        with self.assertRaisesRegex(io.EvidenceError, "g18_bad_receipt"):
            io.json_object(b'{"a":1,"a":2}', 4096, "g18_bad_receipt")

    def test_header_only_psd_is_never_a_round_trip(self):
        for contents in (b"8BPS", b"8BPS" + bytes(128), b"{not a psd}"):
            with self.assertRaisesRegex(io.EvidenceError, "g18_invalid_psd_framing"):
                cut._psd_geometry(contents)

    def test_cli_receipt_gate_never_calls_renderer_or_publisher_on_bad_inputs(self):
        reader, _, _ = self.evidence()
        with patch.object(io, "platform", return_value=object()), \
                patch.object(io, "preview_output"), patch.object(io, "pin_inputs", return_value=nullcontext(reader)), \
                patch.object(cut.anime, "render_anime") as render, patch.object(io, "publish") as publish:
            self.assertEqual(cut.main(["render", "--inputs", "/example", "--receipt-sha256", "f" * 64,
                                       "--out", "/new-evidence"]), 3)
            render.assert_not_called()
            publish.assert_not_called()

    def test_cli_parser_has_no_fixture_or_review_override(self):
        cmd = Path(support.ROOT) / "skills/flow-director/scripts/g18_cut_acceptance.py"
        got = subprocess.run([sys.executable, "-B", str(cmd), "audit", "--inputs", "/not-used",
                              "--receipt-sha256", hashlib.sha256(b"unused").hexdigest(), "--pretend-reviewed"],
                             capture_output=True, timeout=20)
        self.assertEqual(got.returncode, 2)
        self.assertNotIn(b"input_audit_pass", got.stdout)

    def test_native_reader_and_no_overwrite_or_explicit_unsupported(self):
        if sys.platform != "linux" or not hasattr(os, "geteuid") or os.geteuid() == 0:
            with self.assertRaisesRegex(io.EvidenceError, "g18_linux_owner_atomic_boundary_required"):
                io.platform()
            return
        with TemporaryDirectory(prefix="synthetic_g18_io_") as d:
            root = Path(d).resolve()
            incoming = root / "inputs"
            incoming.mkdir()
            (incoming / "item.txt").write_bytes(b"first")
            (incoming / "link.txt").symlink_to(incoming / "item.txt")
            with io.pin_inputs(str(incoming)) as source:
                self.assertEqual(source.capture("item.txt", 12), b"first")
                with self.assertRaises(OSError):
                    source.capture("link.txt", 12)
                source.recheck()
                with self.assertRaisesRegex(io.EvidenceError, "g18_output_overlap"):
                    io.preview_output(str(incoming / "bad"), str(incoming))
                dest = root / "out"
                io.publish(str(dest), {"result.txt": b"first"}, inputs=str(incoming), verify=source.recheck)
                with self.assertRaisesRegex(io.EvidenceError, "g18_output_exists"):
                    io.publish(str(dest), {"result.txt": b"second"}, inputs=str(incoming))
                self.assertEqual((dest / "result.txt").read_bytes(), b"first")
                (incoming / "item.txt").write_bytes(b"second")
                with self.assertRaisesRegex(io.EvidenceError, "g18_capture_changed"):
                    source.recheck()
                self.assertEqual({p.name for p in root.iterdir()}, {"inputs", "out"})
