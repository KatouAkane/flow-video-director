/** Offline geometry stays page-local; Studio loads a single shot only on request. */
import type { StudioClient } from "../job-drawer/client.js";
type MotionState = {
  shot_id: string; revision: string; saved: boolean;
  keys: Key[]; focal_mm: 35 | 50; preview_fps: 50 | 60;
};
type XYZ = [number, number, number];
type Ease = [number, number, number, number];
type Key = { ms: number; pose: XYZ; ease: Ease };
const endMs = 3000;
const graphW = 320, graphH = 112, pad = 10;
const initial = (duration = endMs): Key[] => [
  { ms: 0, pose: [0, 0, 36], ease: [1, 0, 1, 0] },
  { ms: Math.floor(duration * 4 / 5), pose: [8, 0, 36], ease: [.25, .1, .25, 1] },
  { ms: duration, pose: [12, 2, 24], ease: [0, 0, 1, 1] },
];
const clamp = (n: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, n));
const axis = (a: number, b: number, u: number) => {
  const w = 1 - u;
  return 3 * w * w * u * a + 3 * w * u * u * b + u * u * u;
};
function eased(x: number, [x1, y1, x2, y2]: Ease): number {
  if (x === 0 || x === 1) return x;
  let lo = 0, hi = 1;
  for (let k = 0; k < 48; k++) {
    const mid = (lo + hi) / 2;
    if (axis(x1, x2, mid) < x) lo = mid;
    else hi = mid;
  }
  return axis(y1, y2, (lo + hi) / 2);
}

function sample(keys: Key[], frame: number, fps: 50 | 60): { pose: XYZ; ratio: number } {
  const tick = frame * 1000;
  const right = keys.findIndex(key => key.ms * fps > tick);
  if (right < 1) return { pose: keys[right === 0 ? 0 : keys.length - 1].pose, ratio: 0 };
  const a = keys[right - 1], b = keys[right];
  const ratio = eased((tick - a.ms * fps) / ((b.ms - a.ms) * fps), a.ease);
  const mix = (k: number) => a.pose[k] + (b.pose[k] - a.pose[k]) * ratio;
  return { pose: [mix(0), mix(1), clamp(mix(2), 2, 100)], ratio };
}

export function bindSceneDraft(root: Document, client: StudioClient, isBusy: () => boolean): void {
  const anchor = root.querySelector(".panel.reel"), activeView = root.defaultView;
  // The server always supplies this native branding icon; borrow its DOM namespace.
  const boardIconNamespace = root.querySelector(".brand > svg.icon")?.namespaceURI;
  if (!anchor || !activeView || !boardIconNamespace || root.getElementById("flow-scene-draft")) return;
  const view: Window = activeView, ns: string = boardIconNamespace;
  function el<K extends keyof HTMLElementTagNameMap>(into: Element, tag: K, text = ""): HTMLElementTagNameMap[K] {
    const made = root.createElement(tag);
    if (text) made.textContent = text;
    into.append(made);
    return made;
  }
  function svg<K extends keyof SVGElementTagNameMap>(into: Element, tag: K, attrs: Record<string, string>): SVGElementTagNameMap[K] {
    const made = root.createElementNS(ns, tag) as SVGElementTagNameMap[K];
    for (const [key, value] of Object.entries(attrs)) made.setAttribute(key, value);
    into.append(made);
    return made;
  }
  const panel = root.createElement("details");
  panel.id = "flow-scene-draft";
  panel.className = "panel";
  anchor.after(panel);
  const heading = el(panel, "summary", "运镜草稿 · 仅预览/不保存");
  const scope = el(panel, "p", "仅用内置几何示例。调整不会保存、导出或改变分镜。");
  const control = el(panel, "fieldset");
  el(control, "legend", "镜头与关键帧");
  const menu = (text: string, name: string, options: readonly [string, string][]) => {
    const select = el(el(control, "label", text), "select");
    select.dataset.control = name;
    for (const [value, label] of options) el(select, "option", label).value = value;
    return select;
  };
  const rate = menu("帧率", "rate", [["60", "60 fps"], ["50", "50 fps"]]);
  const lens = menu("镜头", "lens", [["35", "35 mm"], ["50", "50 mm"]]);
  const which = menu("编辑关键帧", "key", [["0", "起点"], ["1", "中间"], ["2", "终点"]]);
  const numberControl = (text: string, name: string, min: number, max: number, step = 1) => {
    const input = el(el(el(control, "p"), "label", text), "input");
    input.dataset.control = name;
    Object.assign(input, { type: "number", min: String(min), max: String(max), step: String(step) });
    return input;
  };
  const time = numberControl("关键帧毫秒", "time", 0, endMs);
  const poseInputs = [numberControl("X 位置", "x", -32, 32), numberControl("Y 位置", "y", -32, 32),
    numberControl("Z 位置", "z", 2, 100)];
  const handles = [numberControl("x1", "x1", 0, 1, .01), numberControl("y1", "y1", -2, 2, .01),
    numberControl("x2", "x2", 0, 1, .01), numberControl("y2", "y2", -2, 2, .01)];
  const frameNumber = numberControl("预览帧序号", "frame", 0, 179);
  const seek = el(el(control, "label", "逐帧拖动"), "input");
  Object.assign(seek, { type: "range", min: "0", step: "1" });
  seek.dataset.control = "seek";
  const play = el(control, "button", "播放"), reset = el(control, "button", "重置草稿");
  play.type = reset.type = "button";
  play.dataset.control = "play";
  reset.dataset.control = "reset";
  const readout = el(el(panel, "p"), "output");
  readout.dataset.role = "frame-readout";
  const graph = svg(panel, "svg", { viewBox: "0 0 320 112", width: "320", height: "112",
    role: "img", "aria-label": "Cubic Bézier 曲线和两个可拖动手柄" });
  graph.dataset.role = "curve";
  graph.setAttribute("preserveAspectRatio", "xMidYMid meet");
  graph.style.touchAction = "none";
  const trace = svg(graph, "path", { fill: "none", stroke: "var(--text)", "stroke-width": "2" });
  const grab = [svg(graph, "circle", { r: "8", fill: "var(--text)" }), svg(graph, "circle", { r: "8", fill: "var(--text)" })];
  // Paint the first draggable handle above its peer when their draft positions coincide.
  grab[0].dataset.handle = "0";
  grab[1].dataset.handle = "1";
  graph.append(grab[0]);
  const projection = svg(panel, "svg", { viewBox: "0 0 320 180", width: "100%", height: "180",
    role: "img", "aria-label": "2.5D 视差示意，不是渲染成片" });
  projection.dataset.role = "planes";
  const proxy = [
    { xyz: [-12, 2, -24], order: 0, w: 12, h: 8 },
    { xyz: [2, 0, 25], order: 1, w: 3, h: 2 },
    { xyz: [5, -2, 25], order: 2, w: 3, h: 2 },
  ];
  let keys = initial(), selected = 0, ordinal = 0, fps: 50 | 60 = 60, focal: 35 | 50 = 35;
  let animation: number | null = null;
  let drag: { pointer: number; handle: number } | null = null;
  const allowed = () => Math.ceil(keys[2].ms * fps / 1000) - 1;
  const xPixel = (v: number) => pad + v * (graphW - 2 * pad);
  const yPixel = (v: number) => pad + (2 - v) * (graphH - 2 * pad) / 4;
  function draw(): void {
    const at = keys[selected];
    const out = sample(keys, ordinal, fps), [x, y, z] = out.pose;
    const [x1, y1, x2, y2] = at.ease;
    time.max = String(keys[2].ms);
    time.value = String(at.ms);
    time.disabled = selected !== 1;
    poseInputs.forEach((input, k) => input.value = String(at.pose[k]));
    handles.forEach((input, k) => { input.value = String(at.ease[k]); input.disabled = selected === keys.length - 1; });
    frameNumber.max = seek.max = String(allowed());
    frameNumber.value = seek.value = String(ordinal);
    readout.value = "第 " + ordinal + " 帧 · " + (ordinal * 1000 / fps).toFixed(2) + " ms · X " + x.toFixed(3);
    readout.dataset.frame = String(ordinal);
    readout.dataset.x = x.toFixed(7);
    readout.dataset.eased = out.ratio.toFixed(9);
    trace.setAttribute("d", "M" + xPixel(0) + " " + yPixel(0) + " C" + xPixel(x1) + " " + yPixel(y1) + " " +
      xPixel(x2) + " " + yPixel(y2) + " " + xPixel(1) + " " + yPixel(1));
    grab.forEach((point, k) => {
      point.setAttribute("cx", String(xPixel(at.ease[k * 2])));
      point.setAttribute("cy", String(yPixel(at.ease[k * 2 + 1])));
      point.style.display = selected === keys.length - 1 ? "none" : "";
    });
    projection.replaceChildren();
    const visible = proxy.map(p => ({ ...p, depth: z - p.xyz[2] })).filter(p => p.depth > 1)
      .sort((a, b) => b.depth - a.depth || a.order - b.order);
    projection.dataset.clipped = String(proxy.length - visible.length);
    for (const plane of visible) {
      const scale = (320 * focal / 36) / plane.depth;
      const w = plane.w * scale, h = plane.h * scale;
      svg(projection, "rect", { x: String(160 + (plane.xyz[0] - x) * scale - w / 2),
        y: String(90 - (plane.xyz[1] - y) * scale - h / 2), width: String(w), height: String(h),
        fill: "var(--panel)", stroke: "var(--text)", "stroke-width": "2", "data-plane": String(plane.order) });
    }
  }
  function pause(): void {
    if (animation !== null) view.cancelAnimationFrame(animation);
    animation = null;
    play.textContent = "播放";
  }
  const edit = (input: HTMLInputElement, integer: boolean, apply: (value: number) => void, event = "change") => {
    input.addEventListener(event, e => {
      if (!e.isTrusted || input.disabled) return;
      pause();
      const value = input.valueAsNumber;
      if (Number.isFinite(value) && (!integer || Number.isInteger(value)) &&
          value >= Number(input.min) && value <= Number(input.max)) apply(value);
      draw();
    });
  };
  edit(time, true, ms => { if (selected === 1 && ms > keys[0].ms && ms < keys[2].ms) keys[1].ms = ms; });
  poseInputs.forEach((input, k) => edit(input, true, n => keys[selected].pose[k] = n));
  handles.forEach((input, k) => edit(input, false, n => keys[selected].ease[k] = n));
  edit(frameNumber, true, n => ordinal = n);
  edit(seek, true, n => ordinal = n, "input");
  which.addEventListener("change", e => { if (e.isTrusted && /^[012]$/.test(which.value)) { pause(); selected = Number(which.value); draw(); } });
  lens.addEventListener("change", e => { if (e.isTrusted && (lens.value === "35" || lens.value === "50")) { focal = lens.value === "35" ? 35 : 50; draw(); } });
  rate.addEventListener("change", e => {
    if (!e.isTrusted || (rate.value !== "50" && rate.value !== "60")) return;
    pause();
    const next = rate.value === "50" ? 50 : 60;
    ordinal = Math.round(ordinal * next / fps); fps = next; ordinal = Math.min(ordinal, allowed()); draw();
  });
  reset.addEventListener("click", e => {
    if (!e.isTrusted) return;
    pause(); drag = null;
    keys = initial(keys[2].ms); selected = ordinal = 0; fps = 60; focal = 35;
    rate.value = "60"; lens.value = "35"; which.value = "0"; draw();
  });
  play.addEventListener("click", e => {
    if (!e.isTrusted || !panel.open) return;
    if (animation !== null) { pause(); return; }
    if (ordinal === allowed()) ordinal = 0;
    const from = ordinal, start = view.performance.now();
    play.textContent = "暂停";
    const step = (now: number) => {
      if (!panel.open || !panel.isConnected) { pause(); return; }
      ordinal = Math.min(allowed(), from + Math.max(0, Math.floor((now - start) * fps / 1000)));
      draw();
      if (ordinal >= allowed()) pause(); else animation = view.requestAnimationFrame(step);
    };
    animation = view.requestAnimationFrame(step);
  });
  panel.addEventListener("toggle", () => { if (!panel.open) { drag = null; pause(); } });
  grab.forEach((handle, k) => handle.addEventListener("pointerdown", e => {
    if (!e.isTrusted || control.disabled || e.button !== 0 || selected === keys.length - 1) return;
    pause();
    graph.setPointerCapture(e.pointerId);
    drag = { pointer: e.pointerId, handle: k };
  }));
  graph.addEventListener("pointermove", e => {
    if (!e.isTrusted || drag?.pointer !== e.pointerId || selected === keys.length - 1) return;
    const matrix = graph.getScreenCTM(), k = drag.handle * 2;
    if (!matrix) return;
    const local = new DOMPoint(e.clientX, e.clientY).matrixTransform(matrix.inverse());
    const px = (local.x - pad) / (graphW - 2 * pad);
    const py = 2 - (local.y - pad) * 4 / (graphH - 2 * pad);
    if (!Number.isFinite(px) || !Number.isFinite(py)) return;
    keys[selected].ease[k] = Math.round(clamp(px, 0, 1) * 100) / 100;
    keys[selected].ease[k + 1] = Math.round(clamp(py, -2, 2) * 100) / 100;
    draw();
  });
  graph.addEventListener("lostpointercapture", () => { drag = null; });
  if (client.enabled && root.body.classList.contains("studio") && view.location.protocol === "http:" && view.location.hostname === "127.0.0.1") {
    heading.textContent = "镜头运镜 · 本地工程";
    scope.textContent = "载入当前镜头后编辑；仅保存运镜会写入工程。帧率仅用于预览。";
    const row = el(panel, "fieldset");
    row.className = "motion-io";
    control.before(row);
    el(row, "legend", "本地工程");
    const target = el(el(row, "label", "当前镜头"), "select");
    target.dataset.motion = "shot";
    const cards = Array.from(root.querySelectorAll<HTMLElement>("[data-shot-card]"));
    for (const card of cards) {
      const sid = card.dataset.shotCard ?? "";
      el(target, "option", sid).value = sid;
    }
    const reload = el(row, "button", "载入镜头");
    const save = el(row, "button", "保存运镜");
    reload.type = save.type = "button";
    reload.dataset.motion = "load";
    save.dataset.motion = "save";
    const notice = el(row, "output");
    notice.setAttribute("role", "status");
    notice.dataset.motion = "status";
    let generation = 0;
    let revision = "";
    const current = () => cards.find((card) => card.classList.contains("selected")) ?? cards[0];
    const detach = () => {
      pause();
      drag = null;
      generation++;
      revision = "";
      target.value = current()?.dataset.shotCard ?? "";
      save.disabled = control.disabled = true;
      reload.disabled = !target.value;
      notice.value = "请先载入镜头";
    };
    target.addEventListener("change", (e) => {
      if (!e.isTrusted) return;
      cards.forEach((card) => card.classList.toggle("selected", card.dataset.shotCard === target.value));
      detach();
    });
    for (const jump of root.querySelectorAll("[data-jump]")) {
      jump.addEventListener("click", () => {
        if (current()?.dataset.shotCard !== target.value) detach();
      });
    }
    const transfer = async (e: Event, write: boolean) => {
      const sid = target.value;
      if (!e.isTrusted || !panel.open || !panel.isConnected || reload.disabled || !root.body.classList.contains("studio") || sid !== current()?.dataset.shotCard) return;
      if (write && (!revision || save.disabled)) return;
      if (isBusy()) {
        notice.value = "请等待当前任务结束";
        return;
      }
      const ticket = generation;
      const data = write ? { shot_id: sid, revision, keys, focal_mm: focal, preview_fps: fps } : { shot_id: sid };
      pause();
      drag = null;
      reload.disabled = save.disabled = control.disabled = true;
      notice.value = write ? "正在保存" : "正在载入";
      try {
        const reply = await client.motion(data, write) as MotionState;
        if (ticket !== generation) return;
        if (reply.saved !== write || reply.shot_id !== sid || !/^[0-9a-f]{64}$/.test(reply.revision) || !Array.isArray(reply.keys) || reply.keys.length !== 3) throw new Error("motion_receipt");
        keys = reply.keys;
        focal = reply.focal_mm;
        fps = reply.preview_fps;
        selected = ordinal = 0;
        rate.value = String(fps);
        lens.value = String(focal);
        which.value = "0";
        draw();
        revision = reply.revision;
        reload.disabled = save.disabled = control.disabled = false;
        notice.value = sid + (write ? " · 上次写入成功" : " · 已载入");
      } catch {
        if (ticket !== generation) return;
        revision = "";
        reload.disabled = false;
        notice.value = "工程已变化或连接失败，请重新载入";
      }
    };
    reload.addEventListener("click", (e) => void transfer(e, false));
    save.addEventListener("click", (e) => void transfer(e, true));
    detach();
  }
  draw();
}
