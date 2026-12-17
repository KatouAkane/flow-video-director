"""Tokened loopback camera edits. Never accept a path, job, price or arbitrary layer."""
import hashlib
import json
import re
import secrets


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate field")
    return result


def _revision(plan, sid):
    encoded = json.dumps(["flow.motion.v1", sid, plan], sort_keys=True, allow_nan=False,
                         separators=(",", ":")).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def _snapshot(plan, shot, saved):
    end = round(shot["duration_sec"] * 1000)
    fps = 50 if plan["fps"] == 50 else 60
    focal = 35
    keys = [dict(ms=0, pose=[0, 0, 36], ease=[1, 0, 1, 0]),
            dict(ms=end * 4 // 5, pose=[8, 0, 36], ease=[.25, .1, .25, 1]),
            dict(ms=end, pose=[12, 2, 24], ease=[0, 0, 1, 1])]
    if "comp_layers" in shot:
        camera, = shot["comp_layers"]
        focal, fps = camera["focal_mm"], camera["preview_fps"]
        keys = [dict(ms=k["ms"], pose=k["value"], ease=k["easing"]) for k in camera["tracks"]["position"]]
    return dict(shot_id=shot["shot_id"], revision=_revision(plan, shot["shot_id"]),
                keys=keys, focal_mm=focal, preview_fps=fps, saved=saved)


def _apply(studio, request, write):
    allowed = {"shot_id", "revision", "keys", "preview_fps", "focal_mm"} if write else {"shot_id"}
    if not isinstance(request, dict) or set(request) != allowed or not isinstance(request["shot_id"], str):
        raise ValueError("Invalid camera request")
    sid = request["shot_id"]
    plan = studio.read_plan()
    if plan != studio.plan:
        return {"error": "motion_project_changed"}, 409
    shot = next((s for s in plan["shots"] if s["shot_id"] == sid), None)
    if shot is None:
        return {"error": "motion_unknown_shot"}, 404
    if write:
        revision = request["revision"]
        if (not isinstance(revision, str) or not re.fullmatch("[0-9a-f]{64}", revision)
                or not secrets.compare_digest(revision, _revision(plan, sid))):
            return {"error": "motion_stale"}, 409
        keys = request["keys"]
        if (not isinstance(keys, list) or len(keys) != 3
                or any(not isinstance(k, dict) or set(k) != {"ms", "pose", "ease"} for k in keys)):
            raise ValueError("Invalid camera keys")
        track = [dict(ms=k["ms"], value=k["pose"], easing=k["ease"]) for k in keys]
        shot["comp_layers"] = [dict(id="studio_camera", kind="camera", focal_mm=request["focal_mm"],
                                    preview_fps=request["preview_fps"], tracks=dict(position=track))]
        # Validates every scalar, vector and time; rechecks disk before atomic replacement.
        studio.save_plan(plan)
    return _snapshot(plan, shot, write), 200


def handle_motion(handler, studio, host):
    """The outer Studio handler checked Host and token before dispatching any PATCH."""
    if handler.path != "/api/scene-motion" or handler.command not in ("POST", "PATCH"):
        return handler.send_json({"error": "motion_unknown_route"}, 404)
    headers = handler.headers
    if (headers.get_all("Origin") != ["http://" + host] or headers.get_all("Host") != [host]
            or len(headers.get_all("X-Flow-Token", [])) != 1):
        return handler.send_json({"error": "motion_local_origin_required"}, 403)
    sizes = headers.get_all("Content-Length", [])
    if (headers.get_all("Transfer-Encoding") or len(sizes) != 1
            or not re.fullmatch("[0-9]{1,4}", sizes[0]) or not 0 < int(sizes[0]) <= 8192
            or len(headers.get_all("Content-Type", [])) != 1 or headers.get_content_type() != "application/json"):
        return handler.send_json({"error": "motion_bad_request"}, 400)
    try:
        handler.connection.settimeout(5)
        size = int(sizes[0])
        raw = handler.rfile.read(size)
        if len(raw) != size:
            raise ValueError("Incomplete camera request")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        if not studio.lock.acquire(blocking=False):
            return handler.send_json({"error": "motion_busy"}, 409)
        try:
            result, status = _apply(studio, data, handler.command == "PATCH")
        finally:
            studio.lock.release()
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError, TimeoutError):
        return handler.send_json({"error": "motion_bad_request"}, 400)
    except OSError:
        return handler.send_json({"error": "motion_io_failed"}, 500)
    return handler.send_json(result, status)
