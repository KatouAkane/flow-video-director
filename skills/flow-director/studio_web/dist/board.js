/* flow-board-v1 source=21fdd5dcf8f15eb5a8e77a45bba920859d99735c3df1fecc7335486fadb67bad payload=85c4bdb35fc7c27308e0f2fed89b6cfc50a818cc99b4318f31d8c9aec01aae60 */
"use strict";
"use strict";
(() => {
  // skills/flow-director/studio_web/src/types/dom.ts
  function find(scope, selector) {
    return scope.querySelector(selector);
  }
  function must(scope, selector) {
    const element = find(scope, selector);
    if (!element) throw new Error("Missing board element: " + selector);
    return element;
  }
  function all(scope, selector) {
    return Array.from(scope.querySelectorAll(selector));
  }
  function errorMessage(error) {
    return error instanceof Error ? error.message : String(error);
  }

  // skills/flow-director/studio_web/src/types/protocol.ts
  var POST_JOB_ACTIONS = [
    "rig-preview",
    "clean-patch",
    "close-loop",
    "extract-tail",
    "arc-lock",
    "render-pack",
    "making-of"
  ];
  var JOB_ACTIONS = [...POST_JOB_ACTIONS, "qa", "preview", "assemble", "export-draft"];
  function isShotJobAction(value) {
    return value === "rig-preview" || value === "clean-patch" || value === "close-loop" || value === "extract-tail" || value === "render-pack";
  }
  function isDockAction(value) {
    return value === "approve" || value === "preview" || value === "assemble" || value === "making-of" || value === "export-draft";
  }
  function isCloudAction(value) {
    return value === "connect" || value === "disconnect" || value === "teardown" || value === "export-bundle";
  }

  // skills/flow-director/studio_web/src/monitor-hud/render.ts
  function isHudMode(value) {
    return value === "patch" || value === "arc" || value === "play";
  }
  function setMonitorMode(card, svg, mode) {
    must(card, ".monitor").dataset.mode = mode;
    for (const button of all(card, "[data-hud]")) {
      button.setAttribute("aria-pressed", String(button.dataset.hud === mode));
    }
    const video = must(card, "video");
    if (mode !== "play") video.pause();
    video.controls = mode === "play";
    must(card, ".screen").classList.toggle("editing", mode !== "play");
    svg.setAttribute("aria-label", mode === "arc" ? "拖拽定位主体弧顶" : "拖拽框选水印区域");
  }
  var rectanglePath = ([l, t, r, b]) => "M" + l + " " + t + " H" + r + " V" + b + " H" + l + " Z";
  var area = ([l, t, r, b]) => (r - l) * (b - t);
  function drawWatermark(card, svg, box, busy) {
    const { width: w, height: h } = svg.viewBox.baseVal;
    const [l, t, r, b] = box;
    const expand = (d) => [
      Math.max(0, Math.floor(l * w) - d),
      Math.max(0, Math.floor(t * h) - d),
      Math.min(w, Math.ceil(r * w) + d),
      Math.min(h, Math.ceil(b * h) + d)
    ];
    const rect = (selector, [x, y, right, bottom]) => {
      const node = must(svg, selector);
      node.setAttribute("x", String(x));
      node.setAttribute("y", String(y));
      node.setAttribute("width", String(right - x));
      node.setAttribute("height", String(bottom - y));
    };
    const core = expand(0), fade = expand(12), ring = expand(22);
    rect(".box", core);
    rect(".fade", fade);
    must(svg, ".ring").setAttribute("d", rectanglePath(ring) + rectanglePath(fade));
    const pixels = area(ring) - area(fade);
    must(card, ".ring-count").textContent = pixels ? "环带 10 px · " + pixels + " px²" : "无干净环带 · 0 px²";
    card.classList.toggle("invalid", !pixels);
    must(card, "[data-save]").disabled = busy || !pixels;
    must(card, ".coordinates").textContent = JSON.stringify(box);
  }
  function roundEven(value) {
    const lower = Math.floor(value);
    if (value - lower !== 0.5) return Math.round(value);
    return lower % 2 === 0 ? lower : lower + 1;
  }
  function setArcTarget(svg, target) {
    const { width, height } = svg.viewBox.baseVal;
    must(svg, ".target").setAttribute(
      "transform",
      "translate(" + target[0] * width + " " + target[1] * height + ")"
    );
  }
  function drawArc(card, svg, target, anchor, maxZoom) {
    const { width, height } = svg.viewBox.baseVal;
    const factors = [0, 1].map((i) => {
      const t = target[i], s = anchor[i];
      return s === t ? 1 : s < t ? t / s : (1 - t) / (1 - s);
    });
    const zoom = Math.min(maxZoom, Math.max(1, ...factors));
    const crop = must(svg, ".crop");
    const pin = must(svg, ".pin");
    let limited = false;
    for (const [i, size] of [width, height].entries()) {
      const axis = i === 0 ? 0 : 1;
      const full = roundEven(size * zoom);
      const delta = roundEven(anchor[axis] * full) - roundEven(target[axis] * size);
      const origin = Math.max(0, Math.min(full - size, delta));
      limited ||= origin !== delta;
      crop.setAttribute(axis ? "y" : "x", String(origin * size / full));
      crop.setAttribute(axis ? "height" : "width", String(size * size / full));
      pin.setAttribute(axis ? "cy" : "cx", String(anchor[axis] * size));
    }
    const pair = ([x, y]) => x.toFixed(3) + ", " + y.toFixed(3);
    must(card, ".anchor-readout").textContent = "源 " + pair(anchor) + " · 目标 " + pair(target) + " · zoom " + zoom.toFixed(3) + "×" + (limited ? " · 已达过扫上限" : "");
  }
  function displayVideo(card, visible) {
    const video = must(card, "video");
    if (!visible) video.pause();
    video.hidden = !visible;
    must(card, ".screen").classList.toggle("video", visible);
    must(card, "[data-switch]").textContent = visible ? "参考原画" : "查看视频";
    must(card, ".variants").hidden = !visible || must(card, ".ready").hidden;
    const play = find(card, "[data-hud=play]");
    if (play) {
      play.hidden = !visible;
      if (visible) play.click();
      else if (must(card, ".monitor").dataset.mode === "play") {
        must(card, "[data-hud=arc]").click();
      }
    }
  }

  // skills/flow-director/studio_web/src/monitor-hud/interaction.ts
  var clamp = (value) => +Math.min(1, Math.max(0, value)).toFixed(6);
  function decodeTuple(raw, count) {
    const value = JSON.parse(raw ?? "null");
    if (!Array.isArray(value) || value.length !== count) throw new Error("无效的监视器坐标");
    return value;
  }
  function coordinate(value) {
    if (typeof value !== "number" || !Number.isFinite(value) || value < 0 || value > 1) {
      throw new Error("无效的监视器坐标");
    }
    return value;
  }
  function decodePoint(raw) {
    const [x, y] = decodeTuple(raw, 2);
    return [coordinate(x), coordinate(y)];
  }
  function decodeAnchor(raw) {
    const value = JSON.parse(raw ?? "null");
    if (!Array.isArray(value) || value.length !== 2 && value.length !== 3) {
      throw new Error("无效的监视器坐标");
    }
    const point = [coordinate(value[0]), coordinate(value[1])];
    if (value.length === 2) return point;
    const radius = value[2];
    if (typeof radius !== "number" || !Number.isFinite(radius) || radius < 0.05 || radius > 0.5) {
      throw new Error("无效的监视器坐标");
    }
    return [point[0], point[1], radius];
  }
  function decodeRect(raw) {
    const [l, t, r, b] = decodeTuple(raw, 4);
    return [coordinate(l), coordinate(t), coordinate(r), coordinate(b)];
  }
  function bindWatermark(card, ports) {
    const svg = find(card, ".overlay[data-box]");
    if (!svg) return;
    const monitor = must(card, ".monitor");
    const sid = card.dataset.shotCard;
    if (!sid) throw new Error("缺少分镜标识");
    const initial = decodeRect(svg.dataset.box);
    const key = "box:" + sid;
    const draw = (box) => drawWatermark(card, svg, box, ports.isBusy());
    let committed = ports.read(key, initial);
    let start = null;
    let draft = null;
    draw(committed);
    const point = (event) => {
      const bounds = svg.getBoundingClientRect();
      return [
        clamp((event.clientX - bounds.left) / bounds.width),
        clamp((event.clientY - bounds.top) / bounds.height)
      ];
    };
    const move = (event) => {
      if (!start || !event.isPrimary) return;
      const [x, y] = point(event), [a, b] = start;
      if (x === a || y === b) return;
      draft = [Math.min(x, a), Math.min(y, b), Math.max(x, a), Math.max(y, b)];
      draw(draft);
    };
    svg.onpointerdown = (event) => {
      if (!event.isPrimary || event.button !== 0 || monitor.dataset.mode !== "patch") return;
      svg.setPointerCapture(event.pointerId);
      start = point(event);
    };
    svg.onpointermove = move;
    svg.onpointerup = (event) => {
      if (!start || !event.isPrimary) return;
      move(event);
      if (draft) {
        committed = draft;
        ports.store(key, committed);
      }
      start = draft = null;
    };
    svg.onpointercancel = () => {
      if (start) {
        start = draft = null;
        draw(committed);
      }
    };
    must(card, "[data-reset]").onclick = () => {
      committed = initial;
      draw(initial);
      ports.store(key, initial);
    };
    must(card, "[data-save]").onclick = () => ports.run("watermark", { shot_id: sid, watermark_box_norm: committed }, () => ports.flash(sid + " 水印框已保存"));
  }
  function bindOnion(card, index, ports) {
    const image = find(card, ".onion-skin");
    if (!image) return;
    const previous = ports.cards[index - 1];
    if (!previous) throw new Error("缺少前镜叠影来源");
    const toggle = must(card, "[data-onion]");
    const slider = must(card, "[data-opacity]");
    const source = must(card, ".onion-source");
    const output = must(card, ".onion-tools output");
    const opacity = () => {
      image.style.opacity = String(Number(slider.value) / 100);
      output.textContent = slider.value + "%";
    };
    slider.oninput = opacity;
    opacity();
    toggle.onclick = async () => {
      if (!image.hidden) {
        image.hidden = true;
        toggle.setAttribute("aria-pressed", "false");
        source.textContent = "";
        return;
      }
      toggle.disabled = true;
      try {
        if (ports.isStudio && previous.dataset.relay === "true") {
          await ports.loadMedia(image, "relay", previous.dataset.shotCard);
          await image.decode();
          source.textContent = "前镜净尾帧";
        } else {
          throw new Error("暂无前镜尾帧");
        }
      } catch (error) {
        const ref = find(previous, ".screen img:not(.onion-skin)");
        if (!ref) return ports.flash((error instanceof Error ? error.message : "暂无前镜尾帧") + " · 无可用参考原画");
        if (image.src.startsWith("blob:")) URL.revokeObjectURL(image.src);
        image.src = ref.src;
        source.textContent = "前镜参考原画";
      } finally {
        toggle.disabled = false;
      }
      image.hidden = false;
      toggle.setAttribute("aria-pressed", "true");
    };
  }
  function bindArc(card, index, ports) {
    const svg = find(card, ".overlay[data-anchor]");
    if (!svg) return;
    const target = decodePoint(svg.dataset.target);
    const anchor = decodeAnchor(svg.dataset.anchor);
    const maxZoom = Number(svg.dataset.maxZoom);
    const sid = card.dataset.shotCard;
    if (!sid) throw new Error("缺少分镜标识");
    const monitor = must(card, ".monitor");
    const { width: w, height: h } = svg.viewBox.baseVal;
    for (const button of all(card, "[data-hud]")) {
      button.onclick = () => {
        const mode = button.dataset.hud;
        if (isHudMode(mode)) setMonitorMode(card, svg, mode);
      };
    }
    setMonitorMode(card, svg, "arc");
    setArcTarget(svg, target);
    const draw = () => drawArc(card, svg, target, [anchor[0], anchor[1]], maxZoom);
    draw();
    const move = (event) => {
      if (!event.isPrimary || monitor.dataset.mode !== "arc" || !svg.hasPointerCapture(event.pointerId)) return;
      const transform = svg.getScreenCTM();
      if (!transform) return;
      const p = new DOMPoint(event.clientX, event.clientY).matrixTransform(transform.inverse());
      anchor[0] = clamp(p.x / w);
      anchor[1] = clamp(p.y / h);
      draw();
    };
    svg.addEventListener("pointerdown", (event) => {
      if (!event.isPrimary || event.button !== 0 || monitor.dataset.mode !== "arc") return;
      svg.setPointerCapture(event.pointerId);
      move(event);
    });
    svg.addEventListener("pointermove", move);
    svg.addEventListener("pointerup", move);
    must(card, "[data-arc-save]").onclick = () => {
      const saved = anchor.length === 3 ? [anchor[0], anchor[1], anchor[2]] : [anchor[0], anchor[1]];
      return ports.run("arc-lock", { shot_id: sid, arc_anchor_norm: saved }, () => ports.flash(sid + " 弧顶已保存"));
    };
    bindOnion(card, index, ports);
  }
  function bindMonitorHud(card, index, ports) {
    bindWatermark(card, ports);
    bindArc(card, index, ports);
  }

  // skills/flow-director/studio_web/src/monitor-hud/qa-view.ts
  function showMediaModal(modal, target, title) {
    must(modal, "#modal-title").textContent = title;
    for (const element of all(modal, "img,video,pre")) {
      element.hidden = !element.matches(target);
    }
    modal.showModal();
  }
  function renderGate2Readings(card, report) {
    const panel = must(card, ".qa");
    const f = report.frames, a = report.audio, d = f.frame_displacements || [];
    const jitter = f.jitter_frame_indices?.length || 0;
    const collapse = f.collapse_frame_indices?.length || 0;
    const seamValue = f.seam_mse;
    const seam = typeof seamValue === "number" && Number.isFinite(seamValue) ? seamValue.toFixed(2) + " · " + (f.loop_seamless ? "可循环" : "接缝超限") : "未测";
    const count = d.length + 1;
    const max = d.reduce((higher, next) => Math.max(higher, next), 0);
    must(panel, "polyline").setAttribute("points", "0,50 " + d.map((v, i) => 500 * (i + 1) / Math.max(1, d.length) + "," + (50 - 48 * v / Math.max(1, max))).join(" "));
    const range = must(panel, "rect");
    range.setAttribute("x", String(500 * f.best_start_frame / count));
    range.setAttribute("width", String(500 * (f.best_end_frame + 1 - f.best_start_frame) / count));
    const contamination = a.tonal_contamination_score;
    const score = typeof contamination === "number" && Number.isFinite(contamination) ? Math.round(100 * (1 - contamination)) : null;
    const readings = must(panel, ".readings");
    readings.textContent = "位移峰值 " + max.toFixed(2) + " · 跳帧 " + jitter + " · 崩坏 " + collapse + " · 截尾窗 " + f.trim_start_sec.toFixed(2) + "–" + f.trim_end_sec.toFixed(2) + " s · seam_mse " + seam + " · ASMR 纯净度 " + (a.has_audio === false ? "无音轨" : (score === null ? "未测 " : score + "% ") + (a.mute_original ? "静音" : "保留"));
    readings.classList.toggle("bad", Boolean(a.mute_original) || Boolean(collapse));
    must(panel, ".purity").style.setProperty("--score", (score ?? 0) + "%");
    panel.hidden = false;
    must(card, "[data-sheet]").hidden = false;
  }

  // skills/flow-director/studio_web/src/inspector/index.ts
  function bindCopy(root, flash) {
    const copy = async (source) => {
      const text = source.textContent ?? "";
      let ok = false;
      try {
        const clipboard = root.defaultView?.navigator.clipboard;
        if (!clipboard) throw new Error("Clipboard unavailable");
        await clipboard.writeText(text);
        ok = true;
      } catch {
        const box = root.createElement("textarea");
        box.value = text;
        box.style.cssText = "position:fixed;inset:auto 5% 100px;width:90%;height:100px;z-index:10;background:var(--slot);color:var(--text);border:1px solid var(--amber)";
        root.body.append(box);
        box.select();
        box.onblur = () => box.remove();
        try {
          ok = root.execCommand("copy");
        } catch {
          ok = false;
        }
        if (ok) box.remove();
      }
      flash(ok ? "已复制到剪贴板" : "已选中，请按 Ctrl+C");
      return ok;
    };
    for (const button of all(root, "[data-copy]")) {
      button.onclick = () => {
        const selector = button.dataset.copy;
        const source = selector ? find(button.closest("article") || root, selector) : null;
        if (source) void copy(source);
      };
    }
    return copy;
  }
  function bindInspector(options) {
    const { root, cards, modal, prefs, isStudio, isBusy, run, loadMedia, copy, flash, show, refresh } = options;
    let inboxCount = 0;
    function progress() {
      const archived = all(root, "[data-done-check]:checked").length;
      must(root, "#progress").textContent = "已复制 " + all(root, ".is-copied").length + "/" + cards.length + (isStudio ? "　入箱 " + inboxCount : "　归档 " + archived) + "/" + cards.length;
      if (isStudio) must(root, "#inbox").textContent = "已下载归档 " + archived + " / " + cards.length;
    }
    const hudPorts = {
      cards,
      isStudio,
      isBusy,
      read: prefs.read,
      store: prefs.store,
      run,
      flash,
      loadMedia
    };
    cards.forEach((card, index) => {
      const sid = card.dataset.shotCard ?? "";
      if (!sid) return;
      const check = must(card, "[data-done-check]");
      const button = must(card, "[data-copy-btn]");
      const expand = must(card, "[data-expand]");
      expand.onclick = () => {
        const open = expand.getAttribute("aria-expanded") !== "true";
        expand.setAttribute("aria-expanded", String(open));
        expand.textContent = open ? "收起指令" : "展开 5 段指令";
      };
      check.checked = prefs.read("done:" + sid, false);
      card.classList.toggle("is-done", check.checked);
      check.onchange = () => {
        card.classList.toggle("is-done", check.checked);
        prefs.store("done:" + sid, check.checked);
        progress();
      };
      function copied() {
        button.classList.add("is-copied");
        button.classList.remove("primary");
        button.textContent = "已复制 Prompt";
        progress();
      }
      if (prefs.read("copied:" + sid, false)) copied();
      button.onclick = async () => {
        const ok = await copy(must(card, ".prompt-code"));
        if (ok) {
          copied();
          prefs.store("copied:" + sid, true);
        }
      };
      bindMonitorHud(card, index, hudPorts);
      for (const job of all(card, "[data-job]")) {
        job.onclick = () => {
          const action = job.dataset.job;
          if (!isShotJobAction(action)) return;
          const data = { shot_id: sid };
          if (action === "extract-tail" && cards[index + 1]) data.bind_next_shot = true;
          void run(action, data, () => flash(sid + " · " + job.textContent + "完成"));
        };
      }
      const wire = find(card, "[data-wireframe]");
      if (wire) wire.onclick = async () => {
        try {
          await loadMedia(must(modal, "video"), "media", sid, "wireframe");
          show("video", sid + " · 线框预演");
        } catch (error) {
          flash(errorMessage(error));
        }
      };
      const video = must(card, "video");
      const toggle = must(card, "[data-switch]");
      const variants = all(card, "[data-variant]");
      async function view(variant) {
        const key = card.dataset.mediaKey;
        const position = video.currentTime;
        for (const control of [toggle, ...variants]) control.disabled = true;
        try {
          await loadMedia(video, "media", sid, variant);
          if (card.dataset.mediaKey !== key) {
            URL.revokeObjectURL(video.src);
            video.removeAttribute("src");
            return;
          }
          video.currentTime = position;
          variants.forEach((choice) => choice.setAttribute("aria-pressed", String(choice.dataset.variant === variant)));
          if (video.hidden) displayVideo(card, true);
        } catch (error) {
          flash(errorMessage(error));
          void refresh();
        } finally {
          for (const control of [toggle, ...variants]) control.disabled = false;
        }
      }
      variants.forEach((choice) => {
        choice.onclick = () => {
          const variant = choice.dataset.variant;
          if (variant === "raw" || variant === "processed") void view(variant);
        };
      });
      toggle.onclick = () => {
        if (video.hidden && !video.src) void view(must(card, ".ready").hidden ? "raw" : "processed");
        else displayVideo(card, video.hidden);
      };
      must(card, "[data-sheet]").onclick = async () => {
        try {
          await loadMedia(must(modal, "img"), "sheet", sid);
          show("img", sid + " · 12 帧质检接触表");
        } catch (error) {
          flash(errorMessage(error));
        }
      };
      must(card, "[data-audit]").onclick = () => {
        void run("qa", { shot_id: sid }, (report) => {
          renderGate2Readings(card, report);
          flash(sid + " 质检完成");
        });
      };
    });
    progress();
    function updateStatus(statuses) {
      let count = 0;
      for (const card of cards) {
        const status = statuses.find((shot) => shot.shot_id === card.dataset.shotCard);
        if (!status) continue;
        if (status.inbox) count++;
        const wire = find(card, "[data-wireframe]");
        if (wire) wire.disabled = !status.wireframe;
        card.dataset.relay = String(status.relay_tail);
        must(card, ".ready").hidden = !status.processed;
        const patch = find(card, '[data-job="clean-patch"]');
        if (patch) patch.hidden = !status.can_patch;
        const palette = find(card, ".palette");
        if (palette) palette.replaceChildren(...Object.entries(status.palette_hex).map(([key, hex]) => {
          const dot = root.createElement("i");
          dot.style.backgroundColor = hex;
          dot.title = key + " " + hex;
          return dot;
        }));
        const mediaKey = status.media_key || "";
        if (card.dataset.mediaKey !== mediaKey) {
          const video = must(card, "video");
          if (video.src) {
            video.pause();
            URL.revokeObjectURL(video.src);
            video.removeAttribute("src");
            video.load();
          }
          displayVideo(card, false);
          card.dataset.mediaKey = mediaKey;
        }
        must(card, "[data-switch]").hidden = !status.inbox;
        if (status.qa) renderGate2Readings(card, status.qa);
        else {
          must(card, ".qa").hidden = true;
          must(card, "[data-sheet]").hidden = true;
        }
      }
      inboxCount = count;
      progress();
    }
    return { updateStatus };
  }

  // skills/flow-director/studio_web/src/job-drawer/client.ts
  function createStudioClient(root, allowStudio) {
    const view = root.defaultView;
    const token = root.querySelector('meta[name="flow-token"]')?.content ?? "";
    const enabled = Boolean(allowStudio && token && /^https?:$/.test(view?.location.protocol ?? ""));
    async function request(route, data) {
      if (!enabled || !view) throw new Error("离线导演板不连接 Studio");
      const headers = { "X-Flow-Token": token };
      const options = { headers };
      if (data) {
        options.method = "POST";
        headers["Content-Type"] = "application/json";
        options.body = JSON.stringify(data);
      }
      const res = await view.fetch("/api/" + route, options);
      if (!res.ok) {
        const value = await res.json();
        const message = value && typeof value === "object" && "error" in value ? value.error : null;
        throw new Error(typeof message === "string" && message ? message : "请求失败");
      }
      return res;
    }
    async function json(route, data) {
      return await (await request(route, data)).json();
    }
    const loadMedia = async (target, kind, sid, variant) => {
      let route = kind + (sid ? "?shot_id=" + encodeURIComponent(sid) : "");
      if (variant) route += (sid ? "&" : "?") + "variant=" + variant;
      const blob = await (await request(route)).blob();
      if (target.src.startsWith("blob:")) URL.revokeObjectURL(target.src);
      target.src = URL.createObjectURL(blob);
    };
    return {
      enabled,
      state: () => json("state"),
      job: (jobId) => json("job?job_id=" + encodeURIComponent(jobId)),
      submit(action, data) {
        return json("job", { action, ...data });
      },
      write(action, data) {
        return json(action, data);
      },
      cloudStatus: () => json("colab"),
      cloudAction: (data) => json("colab", data),
      exportCloudBundle: () => json("colab", { action: "export-bundle" }),
      loadMedia
    };
  }

  // skills/flow-director/studio_web/src/job-drawer/index.ts
  function createJobDrawer(options) {
    const { root, cards, modal, client, refresh, flash, show } = options;
    const view = root.defaultView;
    const jobBar = must(root, "#job-bar");
    const approved = must(root, '[data-action="approve"]').disabled;
    let busy = false;
    function lockWrites(locked2) {
      busy = locked2;
      const selectors = "[data-job],[data-action],[data-audit],[data-save],[data-arc-save]";
      for (const button of all(root, selectors)) {
        const card = button.closest("article");
        const job = button.dataset.job;
        const needsMedia = button.hasAttribute("data-audit") || !!job && job !== "render-pack" && job !== "rig-preview";
        button.disabled = locked2 || button.dataset.action === "approve" && approved || needsMedia && !card?.dataset.mediaKey || button.hasAttribute("data-save") && !!card?.classList.contains("invalid");
      }
    }
    async function track(initial) {
      const started = performance.now();
      let job = initial;
      jobBar.hidden = false;
      do {
        const pct = job.progress_pct ?? 0;
        must(jobBar, "span").textContent = job.action + " · " + (job.stage || "queued");
        must(jobBar, "progress").value = pct;
        must(jobBar, "output").textContent = pct + "% · " + ((performance.now() - started) / 1e3).toFixed(1) + " s";
        jobBar.classList.toggle("bad", job.status === "failed");
        if (job.status === "failed") throw new Error(job.error);
        if (job.status === "succeeded") return job.result;
        await new Promise((resolve) => setTimeout(resolve, 180));
        job = await client.job(job.job_id);
      } while (true);
    }
    async function locked(task) {
      if (busy) return flash("当前任务仍在运行");
      lockWrites(true);
      try {
        await task();
      } catch (error) {
        flash(errorMessage(error), 8500);
      } finally {
        lockWrites(false);
        await refresh();
      }
    }
    const run = async (action, data, onSuccess) => {
      await locked(async () => {
        const result = action === "approve" ? await client.write("approve", data) : action === "watermark" ? await client.write("watermark", data) : await track(await client.submit(action, data));
        await onSuccess(result);
      });
    };
    async function delivered(action, result) {
      if (action === "approve") {
        view?.location.reload();
        return;
      }
      if (action === "preview" || action === "making-of") {
        const video = must(modal, "video");
        await client.loadMedia(video, action);
        show("video", action === "preview" ? "2s 极速预览成片" : "一鱼两吃 · 分屏幕后花絮");
        if (action === "making-of") {
          try {
            await video.play();
          } catch (error) {
            if (!error || typeof error !== "object" || !("name" in error) || error.name !== "NotAllowedError") throw error;
          }
        }
      } else {
        const path = "path" in result ? result.path : void 0;
        flash(path ? "已交付 · " + path : action + " 已完成", 8500);
      }
    }
    function resume(job) {
      return locked(async () => delivered(job.action, await track(job)));
    }
    function bindDock() {
      for (const button of all(root, "[data-action]")) {
        button.onclick = () => {
          const action = button.dataset.action;
          if (!isDockAction(action)) return;
          if (action === "approve") {
            if (!view?.confirm("确认批准本页 Gate 0 报价并回写工程单？")) return;
            const data = {};
            if (root.body.dataset.high === "1") {
              if (!view.confirm("本次超过单次积分阈值。请再次确认高额报价。")) return;
              data.double_confirmed = true;
            }
            void run(action, data, (result) => delivered(action, result));
            return;
          }
          if (action === "making-of") {
            const ref = find(root, 'article.selected[data-media-key]:not([data-media-key=""])') || cards.find((card) => card.dataset.mediaKey);
            const data = {};
            if (ref?.dataset.shotCard) data.reference_shot_id = ref.dataset.shotCard;
            void run(action, data, (result) => delivered(action, result));
            return;
          }
          void run(action, {}, (result) => delivered(action, result));
        };
      }
    }
    function bindCloud() {
      const toggle = must(root, "#cloud-toggle"), cloud = must(root, "#cloud");
      const secret = must(root, "#secret");
      let cloudBusy = false;
      function cloudState(state) {
        toggle.classList.toggle("connected", state.connected);
        must(root, "#cloud-status").textContent = state.connected ? state.gpu_tier + " · " + state.remote_host + " → " + state.listen_url + (state.drive_synced ? " · Drive 已连接" : "") : state.drive_synced ? "Drive 已同步 · 已请求释放实例" : "本机未连接";
        must(root, "[data-cloud=connect]").disabled = state.connected;
        for (const button of all(root, "[data-cloud=disconnect],[data-cloud=teardown]")) {
          button.disabled = !state.connected;
        }
      }
      async function manageCloud(action) {
        if (cloudBusy) return;
        if (action === "teardown" && !view?.confirm("确认停止 ComfyUI、同步 Drive 并销毁 GPU 实例？")) return;
        cloudBusy = true;
        try {
          if (action === "connect") {
            const token = secret.value.trim();
            secret.value = "";
            const remoteUrl = must(root, "#tunnel").value.trim();
            cloudState(await client.cloudAction({ action, remote_url: remoteUrl, token }));
          } else if (action === "export-bundle") {
            const result = await client.exportCloudBundle();
            flash("已导出 · " + result.notebook, 9500);
          } else {
            cloudState(await (action ? client.cloudAction({ action }) : client.cloudStatus()));
          }
        } catch (error) {
          flash(errorMessage(error), 8e3);
          if (action === "teardown") cloudState({ connected: false });
        } finally {
          cloudBusy = false;
        }
      }
      toggle.onclick = () => {
        cloud.hidden = !cloud.hidden;
        toggle.setAttribute("aria-expanded", String(!cloud.hidden));
        if (cloud.hidden) secret.value = "";
        else {
          must(root, "main").scrollTop = 0;
          void manageCloud();
        }
      };
      for (const button of all(root, "[data-cloud]")) {
        button.onclick = () => {
          if (isCloudAction(button.dataset.cloud)) void manageCloud(button.dataset.cloud);
        };
      }
      void manageCloud();
    }
    return { run, isBusy: () => busy, lockWrites, resume, bindDock, bindCloud };
  }

  // skills/flow-director/studio_web/src/timeline/index.ts
  function boardPreferences(root, projectId) {
    const prefix = "flow-director:" + projectId + ":";
    return {
      store(key, value) {
        try {
          root.defaultView?.localStorage.setItem(prefix + key, JSON.stringify(value));
        } catch {
        }
      },
      read(key, fallback) {
        try {
          const raw = root.defaultView?.localStorage.getItem(prefix + key);
          if (raw == null) return fallback;
          return JSON.parse(raw) ?? fallback;
        } catch {
          return fallback;
        }
      }
    };
  }
  function bindTimeline(root, cards, prefs) {
    const page = root.documentElement, body = root.body;
    const setTheme = (theme) => {
      page.dataset.theme = theme === "light" ? "light" : "dark";
      prefs.store("theme", page.dataset.theme);
    };
    window.__setTheme = setTheme;
    setTheme(new URLSearchParams(root.defaultView?.location.search).get("theme") || prefs.read("theme", "dark"));
    must(root, "#theme-toggle").onclick = () => setTheme(page.dataset.theme === "light" ? "dark" : "light");
    const grid = must(root, "#grid");
    const view = must(root, "#view");
    const layout = (isGrid) => {
      body.classList.toggle("grid", isGrid);
      grid.setAttribute("aria-pressed", String(isGrid));
      view.setAttribute("aria-pressed", String(!isGrid));
      prefs.store("grid", isGrid);
    };
    layout(prefs.read("grid", false));
    grid.onclick = () => layout(true);
    view.onclick = () => layout(false);
    for (const button of all(root, "[data-jump]")) {
      button.onclick = () => {
        const element = root.getElementById("shot-" + button.dataset.jump);
        if (!element || !cards.includes(element)) return;
        cards.forEach((card) => card.classList.toggle("selected", card === element));
        element.scrollIntoView({ behavior: "smooth", block: "start" });
      };
    }
  }
  function toastFor(root) {
    const toast = must(root, "#toast");
    let timer;
    return (text, delay = 4500) => {
      clearTimeout(timer);
      toast.textContent = text;
      toast.hidden = false;
      if (delay) timer = setTimeout(() => {
        toast.hidden = true;
      }, delay);
    };
  }
  function bindModalControls(root, modal, show) {
    must(root, "[data-close]").onclick = () => modal.close();
    must(root, "[data-open]").onclick = () => show("pre", "PowerShell 离线制片流水线");
    modal.onclose = () => find(modal, "video")?.pause();
  }

  // skills/flow-director/studio_web/src/types/bootstrap.ts
  var BOOTSTRAP_ID = "flow-board-state";
  var isRecord = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  function readBoardBootstrap(root) {
    const script = root.querySelector('script[type="application/json"]#' + BOOTSTRAP_ID);
    const value = JSON.parse(script?.textContent ?? "null");
    if (!isRecord(value) || value.schemaVersion !== 1 || typeof value.studio !== "boolean" || !isRecord(value.project) || typeof value.project.id !== "string" || !isRecord(value.quote) || typeof value.quote.canProceed !== "boolean" || typeof value.quote.requiresDoubleConfirm !== "boolean" || !Array.isArray(value.shots) || value.shots.some((shot, index) => !isRecord(shot) || shot.index !== index || typeof shot.id !== "string")) {
      throw new Error("Unsupported Flow board bootstrap");
    }
    return value;
  }

  // skills/flow-director/studio_web/src/state/mount.ts
  var mounted = /* @__PURE__ */ new WeakSet();
  function mountBoard(root = document) {
    if (mounted.has(root)) return;
    const view = root.defaultView;
    if (!view) return;
    const boot = readBoardBootstrap(root);
    const cards = all(root, "[data-shot-card]");
    if (root.body.dataset.project !== boot.project.id || cards.length !== boot.shots.length || cards.some((card, index) => card.dataset.shotCard !== boot.shots[index].id)) {
      throw new Error("Flow board markup does not match the bootstrap");
    }
    const modal = must(root, "#modal");
    const prefs = boardPreferences(root, boot.project.id);
    const flash = toastFor(root);
    const client = createStudioClient(root, boot.studio);
    const show = (target, title) => showMediaModal(modal, target, title);
    bindTimeline(root, cards, prefs);
    const copy = bindCopy(root, flash);
    bindModalControls(root, modal, show);
    let refreshId = 0;
    const jobs = createJobDrawer({ root, cards, modal, client, refresh, flash, show });
    const inspector = bindInspector({
      root,
      cards,
      modal,
      prefs,
      isStudio: client.enabled,
      isBusy: jobs.isBusy,
      run: jobs.run,
      loadMedia: client.loadMedia,
      copy,
      flash,
      show,
      refresh
    });
    mounted.add(root);
    if (!client.enabled) return;
    root.body.classList.add("studio");
    jobs.bindCloud();
    void refresh();
    view.addEventListener("focus", () => {
      void refresh();
    });
    jobs.bindDock();
    async function refresh() {
      if (!client.enabled) return;
      const id = ++refreshId;
      try {
        const state = await client.state();
        if (id !== refreshId) return;
        inspector.updateStatus(state.shots);
        jobs.lockWrites(jobs.isBusy());
        if (!jobs.isBusy() && state.active_job.status === "running") void jobs.resume(state.active_job);
      } catch (error) {
        flash(errorMessage(error));
      }
    }
  }

  // skills/flow-director/studio_web/src/entry.ts
  mountBoard(document);
})();
