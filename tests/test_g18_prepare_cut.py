"""Small synthetic unit witnesses. Never runs real producers, a renderer or Git."""
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from prepare_g18_cut import (AAC_RATE, CUT, EXPECTED, FRAMES, NATIVE_STAGE, RATE, SAMPLES, SEATS, Fault,
                             capture_set, digest, expected_pin_file, obj, receipt, strict_pcm,
                             validate_probe, verify_result, wire)


def distinct_pins():
    return {k: f"{i:040x}" for i, k in enumerate(SEATS, 1)}


def synthetic_exits():
    return [{"stage": native, "exit": 0} for native in NATIVE_STAGE.values()]


def media_clock_fixture():
    return {"streams":[{"codec_type":"video","codec_name":"h264","width":1280,"height":720,
                         "time_base":"1/24000","duration_ts":FRAMES*1000},
                        {"codec_type":"audio","codec_name":"aac","channels":2,"sample_rate":str(AAC_RATE),
                         "time_base":"1/48000","duration_ts":576000}],
            "frames":[{"media_type":"video","pts":i*1000} for i in range(FRAMES)]
                    + [{"media_type":"audio","pts":i} for i in range(0,576000,1024)],
            "programs":[]}


class CanonicalGlue(unittest.TestCase):
    def test_closed_exact_nonbase_pin_file(self):
        pins = distinct_pins()
        self.assertEqual(expected_pin_file(wire(pins)), pins)
        with self.assertRaisesRegex(Fault, "noncandidate-producer-pin"):
            expected_pin_file(wire({**pins, "flow": SEATS["flow"][1]}))
        with self.assertRaisesRegex(Fault, "noncandidate-producer-pin"):
            expected_pin_file(wire({**pins, "flow": "F"*40}))
        with self.assertRaisesRegex(Fault, "duplicate-json-key"):
            obj(b'{"x":0,"x":1}')

    def test_38_captures_native_exit_binding_and_no_self_hash(self):
        pins = distinct_pins()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            for k, paths in EXPECTED.items():
                for rel in paths:
                    p = root/k/rel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(f"Synthetic unit contract member: {k}/{rel}".encode())
            got = capture_set(root)
            self.assertEqual(len(got), 38)
            fetch = receipt(pins, got, synthetic_exits())
            self.assertEqual(fetch["upstream"]["flow"]["head_sha"], pins["flow"])
            self.assertEqual(fetch["upstream"]["flow"]["branch"], "dot/g17-wave-plus-flow")
            self.assertNotIn("g18_input_receipt.json", fetch["files"])
            self.assertEqual(got["bunko/iris.csrecipe.json"], digest((root/"bunko/iris.csrecipe.json").read_bytes()))
            (root/"bunko/extra.txt").write_bytes(b"Unit only")
            with self.assertRaisesRegex(Fault, "unexpected-capture-file"):
                capture_set(root)
        with self.assertRaisesRegex(Fault, "receipt-closed-set"):
            receipt(pins, {**got,"unapproved":"a"*64}, synthetic_exits())
        with self.assertRaisesRegex(Fault, "missing-native-success"):
            receipt(pins, got, [{"stage":e["stage"],"exit": False} for e in synthetic_exits()])
        with self.assertRaisesRegex(Fault, "missing-native-success"):
            receipt(pins, got, synthetic_exits()[:-1])
        with self.assertRaisesRegex(Fault, "duplicate-stage-exit"):
            receipt(pins, got, synthetic_exits()*2)

    def test_16bit_wav_and_exact_presentation_clocks(self):
        def wav(width):
            b = BytesIO()
            with wave.open(b, "wb") as f:
                f.setparams((2,width,RATE,SAMPLES,"NONE",""))
                f.writeframes(bytes(SAMPLES*2*width))
            return b.getvalue()
        self.assertEqual(len(strict_pcm(wav(2),2)), SAMPLES*4)
        with self.assertRaisesRegex(Fault, "canonical-pcm-clock"):
            strict_pcm(wav(3),2)
        fixture = media_clock_fixture()
        checked = validate_probe(fixture)
        self.assertEqual((checked["video_pts_last"],checked["audio_duration_ticks"]),(287000,576000))
        fixture["frames"][87] = {"media_type":"video","pts":87001}
        with self.assertRaisesRegex(Fault,"mux-picture-pts"):
            validate_probe(fixture)
        fixture = media_clock_fixture()
        fixture["frames"][FRAMES+11]["pts"] += 1
        with self.assertRaisesRegex(Fault,"mux-sound-pts"):
            validate_probe(fixture)

    def test_technical_report_cannot_claim_native_pass(self):
        receipt_sha = "2"*64
        captions = {"some/test.dat":"3"*64}
        review = dict.fromkeys(("first_complete_pass","second_complete_pass","mouth_sync","light_wrap",
                                "blackboard_readability_two_seconds","ducking_pop","parallax_motion"),
                               "staged_not_run")
        report = {"technical_status":"input_audit_pass","cut_id":CUT,"input_receipt_sha256":receipt_sha,
                  "captures_sha256":captions,"sealed": False,"fps":24,"picture_frames":288,
                  "pcm_sample_rate_hz":24000,"pcm_sample_frames":288000,"audio_visual_review":review}
        verify_result(report,"input_audit_pass",receipt_sha,captions)
        review["first_complete_pass"] = "passed"
        with self.assertRaisesRegex(Fault,"unobserved-native-status"):
            verify_result(report,"input_audit_pass",receipt_sha,captions)


if __name__ == "__main__":
    unittest.main()
