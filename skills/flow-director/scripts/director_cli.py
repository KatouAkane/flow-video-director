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

from . import audio_sync, clean_patch, colab_burst, fast_assembler, frame_qa, narrative_lock, quote_gate
from .pack_renderer import PACK_IDS

ALLOWED_ACTIONS = frozenset({
    "import-storyboard", "arc-lock", "extract-tail", "rig-preview", "colab-comfy", "colab-bridge", "colab-teardown",
    "validate", "quote", "board", "export-draft", "qa-cutout",
    "qa-frames", "clean-patch", "audio-plan", "colab-pack", "assemble",
    "qa-audio", "close-loop", "build-timeline", "upscale", "serve", "render-pack", "bunko",
    "render-pv",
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
        if name == "board":
            p.add_argument("--universe", help="读取工程内的 24fps 整集 JSON；- 从标准输入读取")
        if name == "export-draft":
            p.add_argument("--clips", required=True, help="JSON array with shot_id and path")
    p = commands.add_parser("rig-preview", help="本机线框预演")
    p.add_argument("--plan", required=True)
    p.add_argument("--shot-id", required=True)
    p.add_argument("--out", required=True, help="MP4 文件")
    p.add_argument("--project-dir")
    p.add_argument("--preview-placeholder", action="store_true")
    p.add_argument("--blender-out", help="同时导出 Blender 脚本的目录")
    p = commands.add_parser("colab-comfy", help="编译 Drive 工作站或批处理 Notebook")
    source = p.add_mutually_exclusive_group()
    source.add_argument("--plan")
    source.add_argument("--config")
    p.add_argument("--lifecycle-mode", choices=["one_shot_batch", "persistent_remote_backend"])
    p.add_argument("--gpu-tier", choices=["colab_l4", "colab_a100"])
    p.add_argument("--drive-shared-root")
    p.add_argument("--preload-pack-ids", nargs="*", choices=sorted(colab_burst.COMFY_SCRATCH_PACK_CATALOG))
    p.add_argument("--out", required=True)
    for action in ("colab-bridge", "colab-teardown"):
        p = commands.add_parser(action)
        p.add_argument("--remote-url", "--url", required=True)
        auth = p.add_mutually_exclusive_group()
        auth.add_argument("--token")
        auth.add_argument("--token-stdin", action="store_true")
        if action == "colab-bridge":
            p.add_argument("--port", type=int, default=8188)
    p = commands.add_parser("arc-lock", help="检测工程或媒体的构图锚点并输出变换")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--plan")
    source.add_argument("--input", "--image", "--video", "--media")
    p.add_argument("--project-dir")
    p.add_argument("--fps", type=float, default=24.)
    p.add_argument("--target-anchor-norm", type=float, nargs=2)
    p.add_argument("--max-zoom", type=float)
    p.add_argument("--out", "--report", dest="report")
    p = commands.add_parser("extract-tail", help="导出 QA 安全窗口净尾帧")
    p.add_argument("--video", "--input", required=True)
    p.add_argument("--fps", type=float, default=24.)
    p.add_argument("--qa-frames-report", "--qa-report")
    p.add_argument("--clean-base", "--clean-base-image")
    p.add_argument("--box", "--watermark-box-norm", type=float, nargs=4)
    p.add_argument("--out", required=True)
    p = commands.add_parser("qa-cutout", help="检测白边并导出深暗底图（可选 --clean-out 净化透明通道噪声）")
    p.add_argument("--image", required=True)
    p.add_argument("--out")
    p.add_argument("--clean-out", help="输出清除 Alpha=0 隐藏噪声并去白晕后的透明 PNG 路径")
    p = commands.add_parser("qa-frames", help="采样视频并检查跳帧与接缝")
    p.add_argument("--video", required=True)
    p.add_argument("--fps", type=float, required=True, help="采样帧率")
    p.add_argument("--window", type=float)
    p.add_argument("--check-loop-seam", action="store_true")
    p.add_argument("--contact-sheet")
    p.add_argument("--report", help="质检 JSON，写入 qa/<shot_id>.frames.json")
    p = commands.add_parser("qa-audio", help="检测原声中的持续谐波")
    p.add_argument("--media", required=True)
    p.add_argument("--sample-rate", type=int, default=16000)
    p.add_argument("--report", help="质检 JSON，写入 qa/<shot_id>.audio.json")
    p = commands.add_parser("close-loop", help="搜索周期切点并交叉溶解")
    p.add_argument("--frames-dir", required=True)
    p.add_argument("--fps", type=float, required=True)
    p.add_argument("--crossfade-frames", type=int)
    p.add_argument("--min-loop-sec", type=float, default=1.5)
    p.add_argument("--out", required=True)
    p = commands.add_parser("serve", help="启动回环地址导演台")
    p.add_argument("--universe", help="读取工程内的 24fps 整集 JSON；- 从标准输入读取")
    p.add_argument("--plan", required=True)
    p.add_argument("--project-dir", required=True)
    p.add_argument("--port", type=int, default=8788)
    p = commands.add_parser("bunko", help="解析角色卡或指定角色原画与色板")
    p.add_argument("--visual-dna", "--character-card", required=True)
    p.add_argument("--character-id", help="多角色 DNA 必填")
    p = commands.add_parser("import-storyboard", help="从 Comfy 分镜包建立待审核工程")
    p.add_argument("--storyboard", "--source", required=True, help="时间轴 JSON 文件或所在目录")
    p.add_argument("--out", required=True, help="新工程目录或 video_project.json")
    p.add_argument("--project-id")
    p.add_argument("--beat-grid")
    p.add_argument("--character-card", "--visual-dna")
    p.add_argument("--character-id")
    p.add_argument("--bgm")
    p.add_argument("--vocal-dry")
    p = commands.add_parser("build-timeline", help="编译质检截尾、音轨与配乐鼓点")
    p.add_argument("--plan", required=True)
    p.add_argument("--project-dir", required=True)
    p.add_argument("--out", help="默认工程下 work 目录")
    grid = p.add_mutually_exclusive_group()
    grid.add_argument("--bgm-project")
    grid.add_argument("--wav")
    grid.add_argument("--beats", type=float, nargs="+")
    p.add_argument("--max-shift-sec", type=float, default=.18)
    p.add_argument("--render", help="按 clips.json 精确混流输出 MP4")
    p.add_argument("--preview", action="store_true", help="配合 --render 仅预览前 2 秒")
    p = commands.add_parser("upscale", help="本机锁定分块 256、倍率 4")
    p.add_argument("--frames-dir", "--input", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--mode", choices=sorted(quote_gate.ALLOWED_MODES), default="tvc_trailer")
    p.add_argument("--allow-over-300", action="store_true")
    p = commands.add_parser("render-pack", help="用本机 Edge / Chrome 逐帧渲染动效包")
    p.add_argument("--pack", required=True, choices=PACK_IDS)
    p.add_argument("--out", required=True, help="PNG 序列目录或 .mp4 文件")
    p.add_argument("--fps", type=int, choices=[50,60])
    p.add_argument("--aspect-ratio", choices=["16:9", "9:16", "1:1"])
    p.add_argument("--width", type=int)
    p.add_argument("--height", type=int)
    p.add_argument("--start-frame", type=int, default=0)
    p.add_argument("--frames", type=int)
    p.add_argument("--config", help="Typography JSON 文件")
    p = commands.add_parser("render-pv", help="本机 Anime Book PV 预演或成片（Linux 或本地 NTFS，须显式确认且不覆盖）",
                            epilog="Provision owner-only pv/plans, pv/approvals, pv/assets and pv/output. "
                                   "An owner declaration uses Flow/MusicMvPvAssets/1, project_id, project_revision, "
                                   "plan_sha256 and exact asset_id/role/byte_length/sha256 rows. Use --review first.")
    p.add_argument("--project-dir", required=True, help="Absolute path to the owner project; no links")
    p.add_argument("--pv-plan", required=True, help="Logical ID of pv/plans/<id>.json and pv/approvals/<id>.json")
    intent = p.add_mutually_exclusive_group(required=True)
    intent.add_argument("--review", action="store_true", help="Review the current declaration without rendering")
    intent.add_argument("--approve-snapshot", help="Apply the exact reviewed snapshot SHA-256")
    p = commands.add_parser("clean-patch", help="批量回贴序列帧")
    p.add_argument("--frames-dir", required=True)
    p.add_argument("--clean-base", required=True)
    p.add_argument("--box", type=float, nargs=4, default=clean_patch.BOX)
    p.add_argument("--feather", type=int, default=12)
    p.add_argument("--max-shift", type=int, default=4)
    p.add_argument("--out", required=True)
    p = commands.add_parser("audio-plan", help="生成配乐节拍网格")
    p.add_argument("--bgm-project")
    p.add_argument("--wav")
    p.add_argument("--duration", type=float, help="原生节拍默认完整时长，旧格式默认 22 秒")
    p.add_argument("--lyrics-srt", help="导出带注音的双行 SRT")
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


def arc_report(args, plan):
    if plan:
        root = Path(args.project_dir or Path(args.plan).parent).resolve()
        config = plan.get("narrative_arc_lock", {})
        size = quote_gate.NATIVE_720P_SIZES[plan["aspect_ratio"]]
        fps = plan["fps"]
    else:
        from PIL import Image
        config, fps = {}, args.fps
        if Path(args.input).suffix.lower() in fast_assembler.STILLS:
            with Image.open(args.input) as image:
                size = image.size
        else:
            size = (1280, 720)

    def transform(anchor):
        return narrative_lock.compute_arc_lock_transform(
            anchor, args.target_anchor_norm or config.get("target_anchor_norm", narrative_lock.TARGET),
            args.max_zoom if args.max_zoom is not None else config.get("max_zoom", 1.14), *size)

    if not plan:
        return transform(fast_assembler.detect_media_anchor(args.input, fps, size))
    results = {}
    for shot in plan["shots"]:
        anchor = shot.get("arc_anchor_norm")
        if not anchor:
            clip, _ = fast_assembler._resolve_clip(root, shot)
            anchor = fast_assembler.detect_media_anchor(clip["path"], fps, size, clip["source_start_sec"],
                                                        clip["duration_sec"])
        results[shot["shot_id"]] = transform(anchor)
    return results


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.action not in ALLOWED_ACTIONS:
            raise ValueError(f"[REDLINE_VIOLATION] unauthorized action: {args.action}")
        plan = None
        if getattr(args, "plan", None):
            plan = read_json(args.plan)
            errors = quote_gate.validate_project_plan(plan, getattr(args, "out", None))
            if errors:
                raise ValueError("\n".join(errors))
        action = args.action
        if action == "validate":
            result = {"valid": True}
        elif action == "rig-preview":
            from .camera_rig_3d import compile_blender_rig_bundle, render_local_wireframe_preview
            shot = next((x for x in plan["shots"] if x["shot_id"] == args.shot_id
                         and x["kind"] == "colab_3d_v2v_shot"), None)
            if not shot:
                raise ValueError("Expected a 3D shot ID")
            options = dict(fps=plan["fps"], aspect_ratio=plan["aspect_ratio"])
            result = render_local_wireframe_preview(
                shot, args.out, project_dir=args.project_dir or Path(args.plan).parent,
                preview_placeholder=args.preview_placeholder, **options)
            if args.blender_out:
                result["blender"] = compile_blender_rig_bundle(shot, args.blender_out, **options)
        elif action == "colab-comfy":
            config = plan or (read_json(args.config) if args.config else {})
            workspace = config.get("colab_workspace", config)
            for key in ("lifecycle_mode", "gpu_tier", "drive_shared_root", "preload_pack_ids"):
                if getattr(args, key) is not None:
                    workspace[key] = getattr(args, key)
            result = colab_burst.compile_colab_comfy_bundle(config, args.out)
        elif action in ("colab-bridge", "colab-teardown"):
            from .colab_bridge import ColabLoopbackBridge
            token = sys.stdin.readline().strip() if args.token_stdin else args.token or os.getenv("FLOW_COLAB_TOKEN")
            bridge = ColabLoopbackBridge(args.remote_url, token, getattr(args, "port", 8188))
            if action == "colab-teardown":
                result = {"drive_synced": bridge.teardown().get("drive_synced") is True}
            else:
                bridge.health()
                bridge.start()
                print(bridge.listen_url, flush=True)
                try:
                    while bridge.thread.is_alive():
                        bridge.thread.join(1)
                except KeyboardInterrupt:
                    return 0
                finally:
                    bridge.close()
                return 0
        elif action == "arc-lock":
            result = arc_report(args, plan)
        elif action == "extract-tail":
            result = narrative_lock.extract_clean_relay_tail(
                args.video, args.out, fps=args.fps, clean_base_image=args.clean_base,
                watermark_box_norm=args.box,
                qa_frames_report=read_json(args.qa_frames_report) if args.qa_frames_report else None)
        elif action == "quote":
            result = quote_gate.estimate_quote(plan)
        elif action in ("board", "serve"):
            universe = None
            if args.universe:
                from .universe_board import load_universe_cli
                project = args.project_dir if action == "serve" else Path(args.plan).absolute().parent
                universe = load_universe_cli(args.universe, project)
            if action == "board":
                result = quote_gate.render_director_board_html(plan, quote_gate.estimate_quote(plan), args.out,
                                                              plan_path=args.plan, universe=universe)
            else:
                from .studio_server import serve
                serve(args.plan, args.project_dir, args.port, universe=universe)
                return 0
        elif action == "render-pv":
            from .pv_local_cli import run_local_preview
            result = run_local_preview(args.project_dir, args.pv_plan, review=args.review,
                                       approve_snapshot=args.approve_snapshot)
        elif action == "render-pack":
            from .pack_renderer import render_pack
            result = render_pack(args.pack, args.out, fps=args.fps, aspect_ratio=args.aspect_ratio,
                                 width=args.width, height=args.height, start_frame=args.start_frame,
                                 frames=args.frames, config=read_json(args.config) if args.config else None)
        elif action == "import-storyboard":
            from .stage1 import import_storyboard
            path = import_storyboard(args.storyboard, args.out, project_id=args.project_id,
                                     beat_grid=args.beat_grid, card=args.character_card,
                                     character_id=args.character_id, bgm=args.bgm, vocal_dry=args.vocal_dry)
            result = dict(video_project=str(path), quote=quote_gate.estimate_quote(read_json(path)))
        elif action == "bunko":
            result = quote_gate.resolve_bunko_visual_dna(args.visual_dna, args.character_id)
        elif action == "build-timeline":
            if args.preview and not args.render:
                raise ValueError("--preview requires --render")
            if args.render and quote_gate.output_path(args.render).suffix.lower() != ".mp4":
                raise ValueError("--render requires an MP4 destination")
            result = fast_assembler.compile_project_timeline(
                plan, args.project_dir, args.out, beat_times=args.beats, bgm_project=args.bgm_project,
                wav_path=args.wav, max_shift_sec=args.max_shift_sec)
            if args.render:
                result["output"] = str(fast_assembler.assemble_timeline(plan, result, args.render,
                                                                       preview=args.preview))
        elif action == "upscale":
            result = fast_assembler.upscale_frame_directory(args.frames_dir, args.out, args.mode,
                                                             allow_over_300=args.allow_over_300)
        elif action == "close-loop":
            result = frame_qa.close_loop_frame_directory(args.frames_dir, args.out, args.fps,
                                                         args.crossfade_frames, args.min_loop_sec)
        elif action == "qa-audio":
            result = audio_sync.audit_media_asmr_purity(args.media, args.sample_rate)
        elif action == "qa-cutout":
            result = frame_qa.audit_cutout_dark_matte(args.image, args.out, clean_out_png=getattr(args, "clean_out", None))
        elif action == "qa-frames":
            if args.contact_sheet:
                quote_gate.output_path(args.contact_sheet)
            frames = frame_qa.extract_video_frames_ffmpeg(args.video, args.fps)
            result = frame_qa.analyze_frame_sequence(frames, args.fps, args.window, args.check_loop_seam)
            if args.contact_sheet:
                frame_qa.build_contact_sheet_12(frames, args.fps, args.contact_sheet)
        elif action == "audio-plan":
            result = audio_sync.load_beat_grid(args.bgm_project, args.wav, args.duration)
            if args.lyrics_srt:
                result["lyrics_srt"] = str(fast_assembler.export_lyric_srt(result, args.lyrics_srt))
        elif action == "clean-patch":
            result = clean_patch.patch_frame_directory(args.frames_dir, args.clean_base, args.out, args.box,
                                                        args.feather, max_shift_px=args.max_shift)
        elif action == "colab-pack":
            result = colab_burst.generate_colab_job_bundle(read_json(args.job_spec), args.out)
        elif action == "export-draft":
            result = fast_assembler.export_jianying_draft_minimal(
                plan, read_json(args.clips), args.out, project_dir=Path(args.plan).resolve().parent)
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
                tmp_out = quote_gate.output_path(final_out.parent / f".fvd_tmp_{uuid.uuid4().hex}{final_out.suffix}")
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
        if getattr(args, "report", None):
            quote_gate.atomic_write_text(args.report, json.dumps(result, ensure_ascii=False, indent=2))
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return int(action == "qa-cutout" and not result["passed"])
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.SubprocessError) as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
