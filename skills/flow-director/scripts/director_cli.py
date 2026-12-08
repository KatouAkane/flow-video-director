"""Flow Video Director command line entry point."""
import argparse
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "scripts"

from . import audio_sync, clean_patch, colab_burst, fast_assembler, frame_qa, quote_gate

ALLOWED_ACTIONS = frozenset({
    "validate", "quote", "board", "export-draft", "qa-cutout",
    "qa-frames", "clean-patch", "audio-plan", "colab-pack", "assemble",
})


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def parser():
    cli = argparse.ArgumentParser(description="Flow Video Director · 离线制片引擎")
    commands = cli.add_subparsers(dest="action", required=True)
    for name, help_text in (("validate","校验工程与输出目录"), ("quote","计算积分与确认状态"),
                            ("board","生成离线导演台"), ("export-draft","导出剪映草稿")):
        p = commands.add_parser(name, help=help_text)
        p.add_argument("--plan", required=True)
        if name in ("validate", "board", "export-draft"):
            p.add_argument("--out", required=name != "validate")
        if name == "export-draft":
            p.add_argument("--clips", required=True, help="JSON array with shot_id and path")
    p = commands.add_parser("qa-cutout", help="检测白边并导出深暗底图")
    p.add_argument("--image", required=True)
    p.add_argument("--out")
    p = commands.add_parser("qa-frames", help="采样视频并检查跳帧与接缝")
    p.add_argument("--video", required=True)
    p.add_argument("--fps", type=float, required=True, help="采样帧率")
    p.add_argument("--window", type=float)
    p.add_argument("--check-loop-seam", action="store_true")
    p.add_argument("--contact-sheet")
    p = commands.add_parser("clean-patch", help="批量回贴序列帧")
    p.add_argument("--frames-dir", required=True)
    p.add_argument("--clean-base", required=True)
    p.add_argument("--box", type=float, nargs=4, default=clean_patch.BOX)
    p.add_argument("--feather", type=int, default=12)
    p.add_argument("--out", required=True)
    p = commands.add_parser("audio-plan", help="生成配乐节拍网格")
    p.add_argument("--bgm-project")
    p.add_argument("--wav")
    p.add_argument("--duration", type=float, default=22.)
    p = commands.add_parser("colab-pack", help="编译 Colab 任务包")
    p.add_argument("--job-spec", required=True, help="JSON object with command argv and optional models")
    p.add_argument("--out", required=True)
    p = commands.add_parser("assemble", help="压片、快速预览或分屏花絮")
    p.add_argument("--input", required=True, help="video or .ffconcat list")
    p.add_argument("--out", required=True)
    p.add_argument("--audio")
    p.add_argument("--aspect-ratio", choices=["16:9","9:16","1:1"], default="16:9")
    p.add_argument("--resolution", choices=["720p", "1080p", "4k"], default=None)
    p.add_argument("--fps", type=int, choices=[24, 30, 50, 60], default=None)
    p.add_argument("--mix-original", action="store_true", help="保留并混入已核验干净的原声轨（源有音轨时生效）")
    p.add_argument("--hevc", action="store_true", help="优先尝试 HEVC 编码")
    opts = p.add_mutually_exclusive_group()
    opts.add_argument("--making-of", metavar="REFERENCE")
    opts.add_argument("--preview", action="store_true")
    p.add_argument("--cpu", action="store_true")
    return cli


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.action not in ALLOWED_ACTIONS:
            raise ValueError(f"[REDLINE_VIOLATION] unauthorized action: {args.action}")
        if hasattr(args, "plan"):
            plan = read_json(args.plan)
            errors = quote_gate.validate_project_plan(plan, getattr(args, "out", None))
            if errors:
                raise ValueError("\n".join(errors))
        action = args.action
        if action == "validate":
            result = {"valid": True}
        elif action == "quote":
            result = quote_gate.estimate_quote(plan)
        elif action == "board":
            result = quote_gate.render_director_board_html(plan, quote_gate.estimate_quote(plan), args.out)
        elif action == "qa-cutout":
            result = frame_qa.audit_cutout_dark_matte(args.image, args.out)
        elif action == "qa-frames":
            if args.contact_sheet:
                quote_gate.output_path(args.contact_sheet)
            frames = frame_qa.extract_video_frames_ffmpeg(args.video, args.fps)
            result = frame_qa.analyze_frame_sequence(frames, args.fps, args.window, args.check_loop_seam)
            if args.contact_sheet:
                frame_qa.build_contact_sheet_12(frames, args.fps, args.contact_sheet)
        elif action == "audio-plan":
            result = audio_sync.load_beat_grid(args.bgm_project, args.wav, args.duration)
        elif action == "clean-patch":
            result = clean_patch.patch_frame_directory(args.frames_dir, args.clean_base, args.out, args.box, args.feather)
        elif action == "colab-pack":
            result = colab_burst.generate_colab_job_bundle(read_json(args.job_spec), args.out)
        elif action == "export-draft":
            result = fast_assembler.export_jianying_draft_minimal(plan, read_json(args.clips), args.out)
        else:
            final_out = quote_gate.output_path(args.out)
            if args.making_of:
                cmd = fast_assembler.build_making_of_command(args.making_of, args.input, args.out, args.aspect_ratio)
            elif args.preview:
                cmd = fast_assembler.build_upscale_command(
                    args.input, args.out, preview=True, aspect_ratio=args.aspect_ratio, fps=args.fps
                )
            else:
                cmd = fast_assembler.build_ffmpeg_assemble_command(
                    args.input, args.out, args.audio, prefer_nvenc=not args.cpu, hevc=args.hevc,
                    fps=args.fps, mix_original=args.mix_original, aspect_ratio=args.aspect_ratio,
                    target_resolution=args.resolution,
                )
            if cmd and cmd[-1] == str(final_out) and not final_out.is_dir():
                final_out.parent.mkdir(parents=True, exist_ok=True)
                tmp_out = final_out.parent / f".fvd_tmp_{uuid.uuid4().hex}{final_out.suffix}"
                try:
                    subprocess.run([*cmd[:-1], str(tmp_out)], check=True)
                    final_out = quote_gate.output_path(final_out)
                    os.replace(tmp_out, final_out)
                except BaseException:
                    try:
                        if tmp_out.exists():
                            tmp_out.unlink()
                    except OSError:
                        pass
                    raise
            else:
                subprocess.run(cmd, check=True)
            result = args.out
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return int(action == "qa-cutout" and not result["passed"])
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
