import { all, find, must } from '../types/dom.js';
import type { NormPoint, NormRect } from '../types/protocol.js';

export type HudMode = 'patch' | 'arc' | 'play';
type PixelRect = [number, number, number, number];

export function isHudMode(value: unknown): value is HudMode {
  return value === 'patch' || value === 'arc' || value === 'play';
}

export function setMonitorMode(card: HTMLElement, svg: SVGSVGElement, mode: HudMode): void {
  must(card, '.monitor').dataset.mode = mode;
  for (const button of all<HTMLButtonElement>(card, '[data-hud]')) {
    button.setAttribute('aria-pressed', String(button.dataset.hud === mode));
  }
  const video = must<HTMLVideoElement>(card, 'video');
  if (mode !== 'play') video.pause();
  video.controls = mode === 'play';
  must(card, '.screen').classList.toggle('editing', mode !== 'play');
  svg.setAttribute('aria-label', mode === 'arc' ? '拖拽定位主体弧顶' : '拖拽框选水印区域');
}

const rectanglePath = ([l, t, r, b]: PixelRect): string =>
  'M' + l + ' ' + t + ' H' + r + ' V' + b + ' H' + l + ' Z';
const area = ([l, t, r, b]: PixelRect): number => (r - l) * (b - t);

export function drawWatermark(card: HTMLElement, svg: SVGSVGElement, box: NormRect, busy: boolean): void {
  const { width: w, height: h } = svg.viewBox.baseVal;
  const [l, t, r, b] = box;
  const expand = (d: number): PixelRect => [
    Math.max(0, Math.floor(l * w) - d), Math.max(0, Math.floor(t * h) - d),
    Math.min(w, Math.ceil(r * w) + d), Math.min(h, Math.ceil(b * h) + d),
  ];
  const rect = (selector: string, [x, y, right, bottom]: PixelRect): void => {
    const node = must<SVGRectElement>(svg, selector);
    node.setAttribute('x', String(x));
    node.setAttribute('y', String(y));
    node.setAttribute('width', String(right - x));
    node.setAttribute('height', String(bottom - y));
  };
  const core = expand(0), fade = expand(12), ring = expand(22);
  rect('.box', core);
  rect('.fade', fade);
  must<SVGPathElement>(svg, '.ring').setAttribute('d', rectanglePath(ring) + rectanglePath(fade));
  const pixels = area(ring) - area(fade);
  must(card, '.ring-count').textContent = pixels
    ? '环带 10 px · ' + pixels + ' px²'
    : '无干净环带 · 0 px²';
  card.classList.toggle('invalid', !pixels);
  must<HTMLButtonElement>(card, '[data-save]').disabled = busy || !pixels;
  must(card, '.coordinates').textContent = JSON.stringify(box);
}

/** Match Python round at exact ties; the former HUD rounded odd lower .5 ties down. */
function roundEven(value: number): number {
  const lower = Math.floor(value);
  if (value - lower !== .5) return Math.round(value);
  return lower % 2 === 0 ? lower : lower + 1;
}

export function setArcTarget(svg: SVGSVGElement, target: NormPoint): void {
  const { width, height } = svg.viewBox.baseVal;
  must<SVGPathElement>(svg, '.target').setAttribute('transform',
    'translate(' + target[0] * width + ' ' + target[1] * height + ')');
}

export function drawArc(card: HTMLElement, svg: SVGSVGElement, target: NormPoint,
  anchor: NormPoint, maxZoom: number): void {
  const { width, height } = svg.viewBox.baseVal;
  const factors = ([0, 1] as const).map((i) => {
    const t = target[i], s = anchor[i];
    return s === t ? 1 : s < t ? t / s : (1 - t) / (1 - s);
  });
  const zoom = Math.min(maxZoom, Math.max(1, ...factors));
  const crop = must<SVGRectElement>(svg, '.crop');
  const pin = must<SVGCircleElement>(svg, '.pin');
  let limited = false;
  for (const [i, size] of ([width, height] as const).entries()) {
    // A native 720p viewport always has exactly two axes.
    const axis = i === 0 ? 0 : 1;
    const full = roundEven(size * zoom);
    const delta = roundEven(anchor[axis] * full) - roundEven(target[axis] * size);
    const origin = Math.max(0, Math.min(full - size, delta));
    limited ||= origin !== delta;
    crop.setAttribute(axis ? 'y' : 'x', String(origin * size / full));
    crop.setAttribute(axis ? 'height' : 'width', String(size * size / full));
    pin.setAttribute(axis ? 'cy' : 'cx', String(anchor[axis] * size));
  }
  const pair = ([x, y]: NormPoint): string => x.toFixed(3) + ', ' + y.toFixed(3);
  must(card, '.anchor-readout').textContent = '源 ' + pair(anchor) + ' · 目标 ' + pair(target) +
    ' · zoom ' + zoom.toFixed(3) + '×' + (limited ? ' · 已达过扫上限' : '');
}

export function displayVideo(card: HTMLElement, visible: boolean): void {
  const video = must<HTMLVideoElement>(card, 'video');
  if (!visible) video.pause();
  video.hidden = !visible;
  must(card, '.screen').classList.toggle('video', visible);
  must<HTMLButtonElement>(card, '[data-switch]').textContent = visible ? '参考原画' : '查看视频';
  must(card, '.variants').hidden = !visible || must(card, '.ready').hidden;
  const play = find<HTMLButtonElement>(card, '[data-hud=play]');
  if (play) {
    play.hidden = !visible;
    if (visible) play.click();
    else if (must(card, '.monitor').dataset.mode === 'play') {
      must<HTMLButtonElement>(card, '[data-hud=arc]').click();
    }
  }
}
