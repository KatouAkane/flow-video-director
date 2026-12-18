"""G22 local-only animatic plan and CPU preview. This is not a five-track exporter.

The sealed A/B/C/D contracts are read, not migrated. Any future media exchange
needs verified independent video planes and G21 stems. No providers/jobs/network
are used by this entry point. Only synthetic material belongs in public CI.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from contextlib import contextmanager
from fractions import Fraction
from io import BytesIO
import math
import os
from pathlib import Path, PurePosixPath
import signal
import subprocess
import sys
import tempfile
import threading
import wave

from PIL import Image, ImageDraw, ImageFont, ImageOps

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "scripts"

from . import g18_acceptance_io as io
from .fast_assembler import resolve_tool
from .universe_core import AXIS_WARNING, decode_universe_json, plan_universe

FPS = 24
SIZE = (640, 360)
MAX_PLAN_FRAMES = 24 * 60 * FPS
MAX_RENDER_FRAMES = 90 * FPS
WIRE_MAX = 2 * 1024**2
CLIP_MAX = 20 * 1024**2
MASTER_MAX = 20 * 1024**2
MOVIE_MAX = 32 * 1024**2
PROBE_MAX = 2 * 1024**2
TYPES = {"tier1_25d_puppet": "tier1_local_puppet_video",
         "tier2_k1k2_flf2v": "tier2_local_stage_lineart",
         "tier3_krita_sakuga": "tier3_local_keyframe_sketch"}
SUFFIX = {"tier1_local_puppet_video": ".mp4", "tier2_local_stage_lineart": ".png",
          "tier3_local_keyframe_sketch": ".png"}


def require(value, diagnostic, status=3):
    if not value:
        raise io.EvidenceError(diagnostic, status)


def load_json(body, cap, keys, error):
    return io.record(io.json_object(body, cap, error), keys, error)


def target_frame(value, cap):
    require(type(value) is int and 0 <= value < cap, "g22_frame_ordinal")
    return value


def clock_of(frame):
    seconds, n = divmod(frame, FPS)
    hours, sub = divmod(seconds, 3600)
    minutes, seconds = divmod(sub, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}:{n:02}"


def relative_ext(p, ext):
    io.relative(p)
    require(PurePosixPath(p).suffix == ext, "g22_file_type")
    return p


def sidepath(parent, p, ext):
    reference = relative_ext(p, ext)
    return relative_ext((PurePosixPath(parent).parent / reference).as_posix(), ext)


def verify_timing(data, frames):
    timing = load_json(data, WIRE_MAX,
        "schema_version fps duration_sec bpm beat_frames_24fps section_markers recommended_cut_frames_24fps",
        "g22_timing_wire")
    total, bpm = timing["duration_sec"], timing["bpm"]
    require(timing["schema_version"] == "1.0" and type(timing["fps"]) is int and timing["fps"] == FPS
        and type(total) in (int, float) and math.isfinite(total) and total > 0
        and abs(Fraction(str(total)) - Fraction(frames,FPS)) <= Fraction(1,48000)
        and type(bpm) in (int,float) and math.isfinite(bpm) and 10 <= bpm <= 400, "g22_timing_clock")
    for key in ("beat_frames_24fps","recommended_cut_frames_24fps"):
        vals = timing[key]
        require(type(vals) is list and len(vals) <= frames and (key != "beat_frames_24fps" or len(vals)>0),
                "g22_timing_ordinals")
        checked = [target_frame(v,frames) for v in vals]
        require(checked == sorted(set(checked)), "g22_timing_ordinals")
    markers = timing["section_markers"]
    require(type(markers) is list and 1 <= len(markers) <= 1024, "g22_section_markers")
    prior = -1
    for marker in markers:
        io.record(marker, "label sec frame_24fps", "g22_section_field")
        s, n = marker["sec"], target_frame(marker["frame_24fps"],frames)
        require(marker["label"] in ("intro","buildup","drop_chorus","bridge","outro")
            and type(s) in (int,float) and math.isfinite(s) and 0 <= s < total and
            math.floor(s * FPS + .5) == n and n > prior, "g22_section_timing")
        prior = n
    return timing


def verify_dialogue(data, frames):
    d = load_json(data, WIRE_MAX,
        "schema_version fps mixed_master_wav integrated_lufs true_peak_dbtp tracks subtitles_ass subtitles_vtt",
        "g22_dialogue_wire")
    require(d["schema_version"] == "1.0" and type(d["fps"]) is int and d["fps"] == FPS
        and all(type(d[k]) in (int,float) and math.isfinite(d[k]) for k in ("integrated_lufs","true_peak_dbtp")),
        "g22_dialogue_clock")
    tracks = d["tracks"]
    require(type(tracks) is dict and 1 <= len(tracks) <= 16
        and len({r.casefold() for r in tracks}) == len(tracks), "g22_actor_tracks")
    for actor, row in tracks.items():
        require(actor.isascii() and 1 <= len(actor) <= 64 and actor[0].isalnum()
            and all(p.isalnum() or p in "-_" for p in actor),"g22_actor_id")
        io.record(row, "mouth_track_24fps", "g22_actor_track")
        state = row["mouth_track_24fps"]
        require(type(state) is list and len(state) == frames
            and all(x in ("closed","half_a_e","open_a_o") for x in state),"g22_actor_track_clock")
    return d


class Capture:
    def __init__(self, reader, manifest, manifest_sha):
        require(io.sha(manifest_sha), "g22_manifest_sha")
        self.reader = reader
        manifest = relative_ext(manifest,".json")
        data = reader.capture(manifest,WIRE_MAX)
        require(io.digest(data) == manifest_sha,"g22_manifest_changed")
        self.hash = manifest_sha
        self.doc = load_json(data,WIRE_MAX, "schema_version universe timing dialogue files cuts","g22_manifest")
        self.files = self.doc["files"]
        require(self.doc["schema_version"] == "flow-animatic-local/1" and type(self.files) is dict
            and 6 <= len(self.files) <= 4096 and manifest not in self.files and
            len({name.casefold() for name in self.files}) == len(self.files),"g22_manifest_files")
        for p,h in self.files.items():
            io.relative(p)
            require(io.sha(h), "g22_file_sha")

    def read(self, path, cap):
        require(path in self.files,"g22_undeclared_file")
        data = self.reader.capture(path,cap)
        require(io.digest(data) == self.files[path],"g22_file_changed")
        return data


def build_plan(capture):
    spec = capture.doc
    u,c,d = (relative_ext(spec[x],".json") for x in ("universe","timing","dialogue"))
    episode = plan_universe(decode_universe_json(capture.read(u,WIRE_MAX)))
    frames = episode.duration_frames
    require(1 <= frames <= MAX_PLAN_FRAMES, "g22_episode_duration")
    timing = verify_timing(capture.read(c,WIRE_MAX),frames)
    dialogue = verify_dialogue(capture.read(d,WIRE_MAX),frames)
    master,ass,vtt = (sidepath(d, dialogue[k], ext) for k,ext in
        (("mixed_master_wav",".wav"),("subtitles_ass",".ass"),("subtitles_vtt",".vtt")))
    cuts = spec["cuts"]
    require(type(cuts) is dict and set(cuts) == {x.cut_id for x in episode.timeline},"g22_cut_set")
    names = {u,c,d,master,ass,vtt}
    require(len(names)==6, "g22_file_collision")
    out = []
    for cut in episode.timeline:
        item = io.record(cuts[cut.cut_id],"kind path","g22_cut_source_shape")
        kind = item["kind"]
        require(kind == TYPES[cut.tier], "g22_cut_kind_tier")
        path = relative_ext(item["path"],SUFFIX[kind])
        require(path in capture.files and path not in {u,c,d,master,ass,vtt},"g22_cut_source")
        names.add(path)
        out.append(dict(cut_id=cut.cut_id,tier=cut.tier,source_kind=kind,source=path,
            source_sha256=capture.files[path],start_frame=cut.start_frame,end_frame=cut.end_frame,
            duration_frames=cut.duration_frames,preview_substitution=cut.tier!="tier1_25d_puppet",
            axis=cut.axis_warning if cut.axis_warning == AXIS_WARNING else "UNMARKED"))
    require(names == set(capture.files), "g22_capture_set")
    return dict(schema_version="flow-animatic-plan/1",episode_id=episode.episode_id,
        fps=FPS,duration_frames=frames,preview_size=list(SIZE),manifest_sha256=capture.hash,
        beat_frames=timing["beat_frames_24fps"], bpm=timing["bpm"],cuts=out,
        master=master,subtitles_ass=ass,subtitles_vtt=vtt,
        declared_media={k:capture.files[k] for k in sorted(names-{u,c,d})},
        status="planned_unrendered",five_track_export="blocked_requires_separate_verified_planes_and_stems")


def put(path, data):
    with path.open("xb") as fd:
        fd.write(data)


def wav_clock(data, frames):
    try:
        with wave.open(BytesIO(data),"rb") as wav:
            rate, count = wav.getframerate(), wav.getnframes()
            require(rate in (24000,48000) and count == frames*(rate//FPS)
                and (wav.getnchannels(),wav.getsampwidth(),wav.getcomptype()) == (2,2,"NONE"),
                "g22_master_clock")
            require(len(wav.readframes(count)) == count*4,"g22_master_truncated")
    except (wave.Error,EOFError) as e:
        raise io.EvidenceError("g22_invalid_master") from e
    return rate, count


def subtitle(source, header):
    try:
        string = source.decode("utf-8-sig")
    except UnicodeError:
        raise io.EvidenceError("g22_subtitle_encoding") from None
    require(string.startswith(header) and "\x00" not in string, "g22_subtitle_header")
    return source


@contextmanager
def child(command, *, cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=60):
    """Use only a dedicated group; close it on timeout or an incomplete read."""
    local_env = {k:os.environ[k] for k in ("PATH","LANG","LC_ALL") if k in os.environ}
    local_env.update(HOME=str(cwd), TMPDIR=str(cwd))
    p = subprocess.Popen(command,cwd=cwd,env=local_env,start_new_session=True,stdin=stdin,
                         stdout=stdout,stderr=subprocess.DEVNULL,shell=False)
    expired = threading.Event()
    def kill():
        try:
            os.killpg(p.pid,signal.SIGKILL)
        except ProcessLookupError:
            pass
    def expire():
        expired.set()
        kill()
    timer = threading.Timer(timeout,expire)
    timer.daemon = True
    timer.start()
    try:
        yield p
        require(p.wait() == 0, "g22_local_media_exit", 4)
    finally:
        timer.cancel()
        timer.join()
        if p.poll() is None:
            kill()
        for pipe in (p.stdin,p.stdout):
            if pipe is not None:
                pipe.close()
        p.wait(timeout=5)
        require(not expired.is_set(),"g22_local_media_timeout",4)


def probe(ffprobe, path):
    args = [ffprobe,"-v","error","-protocol_whitelist","file","-f","mov","-enable_drefs","0","-show_streams","-show_frames",
            "-show_entries","stream=codec_type,codec_name,width,height,time_base,duration_ts,channels,sample_rate:"
            "frame=media_type,pts","-of","json",str(path)]
    with child(args,cwd=path.parent,stdout=subprocess.PIPE,timeout=45) as p:
        out = p.stdout.read(PROBE_MAX+1)
        require(0 < len(out) <= PROBE_MAX,"g22_probe_budget",4)
    return io.json_object(out,PROBE_MAX,"g22_probe_json")


def video_pts(report, frames, expected_size=None):
    streams, rows = report.get("streams"),report.get("frames")
    require(type(streams) is list and type(rows) is list and all(type(x) is dict for x in streams+rows),
            "g22_probe_shape",4)
    video = [s for s in streams if s.get("codec_type") == "video"]
    require(len(video) == 1 and video[0].get("codec_name") == "h264","g22_video_codec",4)
    v = video[0]
    w,h = v.get("width"),v.get("height")
    require(type(w) is int and type(h) is int and 32<=w<=1920 and 32<=h<=1920
        and w*h<=1920*1080 and (expected_size is None or (w,h)==expected_size),"g22_video_size",4)
    try:
        base = Fraction(v["time_base"])
    except (ValueError,KeyError,TypeError,ZeroDivisionError):
        raise io.EvidenceError("g22_video_timebase",4) from None
    pts = [x.get("pts") for x in rows if x.get("media_type")=="video"]
    require(len(pts) == frames and all(type(t) is int and t*base == Fraction(i,FPS)
                for i,t in enumerate(pts)),"g22_video_pts",4)
    require(type(v.get("duration_ts")) is int and v["duration_ts"]*base == Fraction(frames,FPS),
            "g22_video_duration",4)
    return v, pts


def mux_clock(report, frames):
    video, pts = video_pts(report,frames,SIZE)
    require(len(report["streams"])==2 and all(x.get("media_type") in ("video","audio")
        for x in report["frames"]),"g22_mux_stream_count",4)
    sound = next(s for s in report["streams"] if s["codec_type"]!="video")
    require((sound.get("codec_type"),sound.get("codec_name"),sound.get("channels"),
             sound.get("sample_rate"),sound.get("time_base"))
            == ("audio","aac",2,"48000","1/48000"),"g22_aac_stream",4)
    target = frames*(48000//FPS)
    apts = [x.get("pts") for x in report["frames"] if x["media_type"]=="audio"]
    length = sound.get("duration_ts")
    require(type(length) is int and abs(length-target)<=1024 and len(apts)>0 and apts[0]==0
        and all(type(x) is int for x in apts)
        and target-1024 <= apts[-1] <= target and all(b-a==1024 for a,b in zip(apts,apts[1:])),
        "g22_aac_pts",4)
    return dict(video_frames=len(pts),video_last_pts=pts[-1],video_time_base=video["time_base"],
                audio_codec="aac",audio_sample_rate=48000,audio_duration_ticks=length,audio_pts_last=apts[-1])


def overlay(image, number, cut, beats, bpm, font):
    """Director slate deliberately disjoint from the lower subtitle safe area."""
    page = image.convert("RGBA")
    bar = Image.new("RGBA",page.size,(0,0,0,0))
    d = ImageDraw.Draw(bar)
    w = page.width
    d.rectangle((0,0,w,40),fill=(12,15,24,220))
    label = cut["cut_id"]; beat = bisect_right(beats,number)
    d.text((8,4),f"CUT {label}",fill=(253,250,242),font=font)
    axis = "CROSSED" if cut["axis"] == AXIS_WARNING else "UNMARKED"
    tier = cut["tier"].split("_",1)[0].upper()
    d.text((8,22),f"TC {clock_of(number)} | BPM {bpm:.2f} BEAT {beat} | {tier} | AXIS {axis}",
           fill=(255,208,150) if axis=="CROSSED" else (244,240,227),font=font)
    page.alpha_composite(bar)
    return page.convert("RGB").tobytes()


def still(data, kind):
    try:
        with Image.open(BytesIO(data),formats=("PNG",)) as png:
            require(png.width*png.height <= 1920*1080 and getattr(png,"n_frames",1)==1
                and png.mode in ("L","RGB","RGBA"),"g22_still_dimensions")
            if kind=="tier2_local_stage_lineart":
                require(png.mode=="L" and png.getextrema()[0] < png.getextrema()[1],"g22_stage_plate")
            src = ImageOps.contain(png.convert("RGBA"),SIZE,Image.Resampling.LANCZOS)
    except (OSError,Image.DecompressionBombError) as e:
        raise io.EvidenceError("g22_png_decode") from e
    result = Image.new("RGBA",SIZE,(29,32,42,255))
    result.alpha_composite(src,((SIZE[0]-src.width)//2,(SIZE[1]-src.height)//2))
    return result


@contextmanager
def cut_frames(ffmpeg, ffprobe, work, cut, source):
    n = cut["duration_frames"]
    if cut["source_kind"] != "tier1_local_puppet_video":
        pic = still(source,cut["source_kind"])
        yield (pic for _ in range(n))
        return
    path = work/(cut["cut_id"]+".mp4")
    put(path,source)
    w,h = SIZE
    args = [ffmpeg,"-hide_banner","-nostdin","-v","error","-protocol_whitelist","file","-f","mov",
        "-enable_drefs","0","-i",str(path),"-map","0:v:0","-an","-sn","-dn",
        "-vf",f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2",
        "-fps_mode","passthrough","-c:v","rawvideo","-threads:v","1","-pix_fmt","rgb24","-f","rawvideo","pipe:1"]
    try:
        video_pts(probe(ffprobe,path),n)
        with child(args,cwd=work,stdout=subprocess.PIPE,timeout=120) as p:
            def read_frames():
                for _ in range(n):
                    pixels = p.stdout.read(w*h*3)
                    require(len(pixels)==w*h*3,"g22_early_video_eof",4)
                    yield Image.frombytes("RGB",SIZE,pixels)
            yield read_frames()
            require(p.stdout.read(1)==b"","g22_extra_video_frames",4)
    finally:
        path.unlink(missing_ok=True)


def render(capture, plan):
    frames = plan["duration_frames"]
    require(frames <= MAX_RENDER_FRAMES, "g22_preview_frame_budget")
    master = capture.read(plan["master"],MASTER_MAX)
    rate, sample_count = wav_clock(master,frames)
    ass = subtitle(capture.read(plan["subtitles_ass"],WIRE_MAX),"[Script Info]")
    vtt = subtitle(capture.read(plan["subtitles_vtt"],WIRE_MAX),"WEBVTT")
    ffmpeg,ffprobe = resolve_tool("ffmpeg"),resolve_tool("ffprobe")
    font = ImageFont.load_default()
    w,h = SIZE
    with tempfile.TemporaryDirectory(prefix="flow-g22-") as tmp:
        work = Path(tmp)
        wav = work/"master.wav"
        movie = work/"preview.mp4"
        put(wav,master)
        args = [ffmpeg,"-hide_banner","-nostdin","-v","error","-xerror","-filter_threads","1",
            "-protocol_whitelist","pipe","-f","rawvideo","-pix_fmt","rgb24","-video_size",f"{w}x{h}",
            "-framerate",str(FPS),"-i","pipe:0","-protocol_whitelist","file","-f","wav","-i",str(wav),
            "-map","0:v:0","-map","1:a:0","-map_metadata","-1","-map_chapters","-1","-sn","-dn",
            "-c:v","libx264","-preset","veryfast","-threads:v","1","-bf","0",
            "-pix_fmt","yuv420p","-crf","21","-maxrate","2000000","-bufsize","4000000",
            "-fps_mode","passthrough","-video_track_timescale","24000","-flags:v","+bitexact",
            "-c:a","aac","-ar","48000","-b:a","128k","-flags:a","+bitexact","-fflags","+bitexact",
            "-movflags","+faststart","-fs",str(MOVIE_MAX),"-f","mp4",str(movie)]
        count = 0
        with child(args,cwd=work,stdin=subprocess.PIPE,timeout=300) as enc:
            for cut in plan["cuts"]:
                require(count == cut["start_frame"],"g22_cut_start",4)
                source = capture.read(cut["source"],CLIP_MAX)
                with cut_frames(ffmpeg,ffprobe,work,cut,source) as pics:
                    for pic in pics:
                        enc.stdin.write(overlay(pic,count,cut,plan["beat_frames"],plan["bpm"],font))
                        count += 1
                require(count == cut["end_frame"],"g22_cut_end",4)
            enc.stdin.close()
            require(count == frames,"g22_frame_total",4)
        clock = mux_clock(probe(ffprobe,movie),frames)
        require(0 < movie.stat().st_size <= MOVIE_MAX,"g22_movie_budget",4)
        media = movie.read_bytes()
        require(len(media)==movie.stat().st_size,"g22_movie_changed",4)
    return {"animatic.mp4":media,"mixed_master.wav":master,"dialogue.ass":ass,"dialogue.vtt":vtt}, {
       "clock":clock,"source_pcm_sample_rate":rate,"source_pcm_sample_frames":sample_count,
       "source_master_sha256":io.digest(master),"subtitle_delivery":"original_sidecars_not_burned",
       "audio_mix":"original_ducked_master_once","media_sha256":{"animatic.mp4":io.digest(media),
           "mixed_master.wav":io.digest(master),"dialogue.ass":io.digest(ass),"dialogue.vtt":io.digest(vtt)}}


def main(argv=None):
    import json
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=("plan","preview"))
    p.add_argument("--input-root",required=True)
    p.add_argument("--manifest",default="g22_animatic_manifest.json")
    p.add_argument("--manifest-sha256",required=True)
    p.add_argument("--out",help="New owner-private directory outside input root; preview only")
    args = p.parse_args(argv)
    try:
        require((args.out is not None) == (args.mode=="preview"),"g22_output_mode")
        if args.out is not None:
            io.preview_output(args.out,args.input_root)
        with io.pin_inputs(args.input_root) as reader:
            capture = Capture(reader,args.manifest,args.manifest_sha256)
            plan = build_plan(capture)
            if args.mode=="preview":
                assets, evidence = render(capture,plan)
                plan = plan | evidence | {"status":"measured_local_preview",
                         "native_av_status":"not_run","paid_provider_calls":0}
                report = (json.dumps(plan,ensure_ascii=True,sort_keys=True,allow_nan=False)+"\n").encode("ascii")
                io.publish(args.out,assets|{"animatic_report.json":report},inputs=args.input_root,verify=reader.recheck)
            else:
                reader.recheck()
        print(json.dumps(plan,ensure_ascii=True,sort_keys=True,allow_nan=False))
    except io.EvidenceError as exc:
        print(exc.code,file=sys.stderr)
        return exc.status
    except (OSError,ValueError,subprocess.SubprocessError):
        print("g22_invalid_local_input_or_media_error",file=sys.stderr)
        return 4
    return 0


if __name__=="__main__":
    raise SystemExit(main())
