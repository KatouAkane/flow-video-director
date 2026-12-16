import { all, find, must } from '../types/dom.js';
import type { ActionInputs, MediaKind, MediaVariant, NormAnchor, NormPoint, NormRect } from '../types/protocol.js';
import { drawArc, drawWatermark, isHudMode, setArcTarget, setMonitorMode } from './render.js';

type HudEdits = Pick<ActionInputs, 'watermark' | 'arc-lock'>;

export interface MonitorHudPorts {
  readonly cards: readonly HTMLElement[];
  readonly isStudio: boolean;
  read<T>(key: string, fallback: T): T;
  store<T>(key: string, value: T): void;
  isBusy(): boolean;
  run<K extends keyof HudEdits>(action: K, data: HudEdits[K],
    onSuccess: () => void | Promise<void>): Promise<void>;
  flash(text: string, delay?: number): void;
  loadMedia(target: HTMLImageElement | HTMLMediaElement, kind: MediaKind,
    shotId?: string, variant?: MediaVariant): Promise<void>;
}

const clamp = (value: number): number => +Math.min(1, Math.max(0, value)).toFixed(6);

function decodeTuple(raw: string | undefined, count: 2 | 4): unknown[] {
  const value: unknown = JSON.parse(raw ?? 'null');
  if (!Array.isArray(value) || value.length !== count) throw new Error('无效的监视器坐标');
  return value;
}

function coordinate(value: unknown): number {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0 || value > 1) {
    throw new Error('无效的监视器坐标');
  }
  return value;
}

function decodePoint(raw: string | undefined): NormPoint {
  const [x, y] = decodeTuple(raw, 2);
  return [coordinate(x), coordinate(y)];
}

function decodeAnchor(raw: string | undefined): NormAnchor {
  const value: unknown = JSON.parse(raw ?? 'null');
  if (!Array.isArray(value) || (value.length !== 2 && value.length !== 3)) {
    throw new Error('无效的监视器坐标');
  }
  const point: NormPoint = [coordinate(value[0]), coordinate(value[1])];
  if (value.length === 2) return point;
  const radius: unknown = value[2];
  if (typeof radius !== 'number' || !Number.isFinite(radius) || radius < .05 || radius > .5) {
    throw new Error('无效的监视器坐标');
  }
  return [point[0], point[1], radius];
}

function decodeRect(raw: string | undefined): NormRect {
  const [l, t, r, b] = decodeTuple(raw, 4);
  return [coordinate(l), coordinate(t), coordinate(r), coordinate(b)];
}

function bindWatermark(card: HTMLElement, ports: MonitorHudPorts): void {
  const svg = find<SVGSVGElement>(card, '.overlay[data-box]');
  if (!svg) return;
  const monitor = must(card, '.monitor');
  const sid = card.dataset.shotCard;
  if (!sid) throw new Error('缺少分镜标识');
  const initial = decodeRect(svg.dataset.box);
  const key = 'box:' + sid;
  const draw = (box: NormRect): void => drawWatermark(card, svg, box, ports.isBusy());
  let committed = ports.read(key, initial);
  let start: NormPoint | null = null;
  let draft: NormRect | null = null;
  draw(committed);

  const point = (event: PointerEvent): NormPoint => {
    const bounds = svg.getBoundingClientRect();
    return [clamp((event.clientX - bounds.left) / bounds.width),
      clamp((event.clientY - bounds.top) / bounds.height)];
  };

  const move = (event: PointerEvent): void => {
    if (!start || !event.isPrimary) return;
    const [x, y] = point(event), [a, b] = start;
    if (x === a || y === b) return;
    draft = [Math.min(x, a), Math.min(y, b), Math.max(x, a), Math.max(y, b)];
    draw(draft);
  };

  svg.onpointerdown = (event) => {
    if (!event.isPrimary || event.button !== 0 || monitor.dataset.mode !== 'patch') return;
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
  must<HTMLButtonElement>(card, '[data-reset]').onclick = () => {
    committed = initial;
    draw(initial);
    ports.store(key, initial);
  };
  must<HTMLButtonElement>(card, '[data-save]').onclick = () =>
    ports.run('watermark', { shot_id: sid, watermark_box_norm: committed }, () =>
      ports.flash(sid + ' 水印框已保存'));
}

function bindOnion(card: HTMLElement, index: number, ports: MonitorHudPorts): void {
  const image = find<HTMLImageElement>(card, '.onion-skin');
  if (!image) return;
  const previous = ports.cards[index - 1];
  if (!previous) throw new Error('缺少前镜叠影来源');
  const toggle = must<HTMLButtonElement>(card, '[data-onion]');
  const slider = must<HTMLInputElement>(card, '[data-opacity]');
  const source = must(card, '.onion-source');
  const output = must<HTMLOutputElement>(card, '.onion-tools output');
  const opacity = (): void => {
    image.style.opacity = String(Number(slider.value) / 100);
    output.textContent = slider.value + '%';
  };
  slider.oninput = opacity;
  opacity();
  toggle.onclick = async () => {
    if (!image.hidden) {
      image.hidden = true;
      toggle.setAttribute('aria-pressed', 'false');
      source.textContent = '';
      return;
    }
    toggle.disabled = true;
    try {
      if (ports.isStudio && previous.dataset.relay === 'true') {
        await ports.loadMedia(image, 'relay', previous.dataset.shotCard);
        await image.decode();
        source.textContent = '前镜净尾帧';
      } else {
        throw new Error('暂无前镜尾帧');
      }
    } catch (error) {
      const ref = find<HTMLImageElement>(previous, '.screen img:not(.onion-skin)');
      if (!ref) return ports.flash((error instanceof Error ? error.message : '暂无前镜尾帧') + ' · 无可用参考原画');
      if (image.src.startsWith('blob:')) URL.revokeObjectURL(image.src);
      image.src = ref.src;
      source.textContent = '前镜参考原画';
    } finally {
      toggle.disabled = false;
    }
    image.hidden = false;
    toggle.setAttribute('aria-pressed', 'true');
  };
}

function bindArc(card: HTMLElement, index: number, ports: MonitorHudPorts): void {
  const svg = find<SVGSVGElement>(card, '.overlay[data-anchor]');
  if (!svg) return;
  const target = decodePoint(svg.dataset.target);
  const anchor = decodeAnchor(svg.dataset.anchor);
  const maxZoom = Number(svg.dataset.maxZoom);
  const sid = card.dataset.shotCard;
  if (!sid) throw new Error('缺少分镜标识');
  const monitor = must(card, '.monitor');
  const { width: w, height: h } = svg.viewBox.baseVal;
  for (const button of all<HTMLButtonElement>(card, '[data-hud]')) {
    button.onclick = () => {
      const mode = button.dataset.hud;
      if (isHudMode(mode)) setMonitorMode(card, svg, mode);
    };
  }
  setMonitorMode(card, svg, 'arc');
  setArcTarget(svg, target);
  const draw = (): void => drawArc(card, svg, target, [anchor[0], anchor[1]], maxZoom);
  draw();

  const move = (event: PointerEvent): void => {
    if (!event.isPrimary || monitor.dataset.mode !== 'arc' || !svg.hasPointerCapture(event.pointerId)) return;
    const transform = svg.getScreenCTM();
    if (!transform) return;
    const p = new DOMPoint(event.clientX, event.clientY).matrixTransform(transform.inverse());
    anchor[0] = clamp(p.x / w);
    anchor[1] = clamp(p.y / h);
    draw();
  };
  svg.addEventListener('pointerdown', (event) => {
    if (!event.isPrimary || event.button !== 0 || monitor.dataset.mode !== 'arc') return;
    svg.setPointerCapture(event.pointerId);
    move(event);
  });
  svg.addEventListener('pointermove', move);
  svg.addEventListener('pointerup', move);
  must<HTMLButtonElement>(card, '[data-arc-save]').onclick = () => {
    // Preserve the optional ring radius used by narrative matching; dragging edits only x/y.
    const saved: NormAnchor = anchor.length === 3
      ? [anchor[0], anchor[1], anchor[2]] : [anchor[0], anchor[1]];
    return ports.run('arc-lock', { shot_id: sid, arc_anchor_norm: saved }, () =>
      ports.flash(sid + ' 弧顶已保存'));
  };
  bindOnion(card, index, ports);
}

export function bindMonitorHud(card: HTMLElement, index: number, ports: MonitorHudPorts): void {
  bindWatermark(card, ports);
  bindArc(card, index, ports);
}
