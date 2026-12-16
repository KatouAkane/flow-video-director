import { all, must } from '../types/dom.js';
import type { Gate2Report } from '../types/protocol.js';

export type ModalMedia = 'img' | 'video' | 'pre';

export function showMediaModal(modal: HTMLDialogElement, target: ModalMedia, title: string): void {
  must(modal, '#modal-title').textContent = title;
  for (const element of all<HTMLElement>(modal, 'img,video,pre')) {
    element.hidden = !element.matches(target);
  }
  modal.showModal();
}

export function renderGate2Readings(card: HTMLElement, report: Gate2Report): void {
  const panel = must(card, '.qa');
  const f = report.frames, a = report.audio, d = f.frame_displacements || [];
  const jitter = f.jitter_frame_indices?.length || 0;
  const collapse = f.collapse_frame_indices?.length || 0;
  const seamValue = f.seam_mse;
  const seam = typeof seamValue === 'number' && Number.isFinite(seamValue)
    ? seamValue.toFixed(2) + ' · ' + (f.loop_seamless ? '可循环' : '接缝超限') : '未测';
  const count = d.length + 1;
  const max = d.reduce((higher, next) => Math.max(higher, next), 0);
  must<SVGPolylineElement>(panel, 'polyline').setAttribute('points', '0,50 ' + d.map((v, i) =>
    (500 * (i + 1) / Math.max(1, d.length)) + ',' + (50 - 48 * v / Math.max(1, max))).join(' '));
  const range = must<SVGRectElement>(panel, 'rect');
  range.setAttribute('x', String(500 * f.best_start_frame / count));
  range.setAttribute('width', String(500 * (f.best_end_frame + 1 - f.best_start_frame) / count));
  const contamination = a.tonal_contamination_score;
  const score = typeof contamination === 'number' && Number.isFinite(contamination)
    ? Math.round(100 * (1 - contamination)) : null;
  const readings = must(panel, '.readings');
  readings.textContent = '位移峰值 ' + max.toFixed(2) + ' · 跳帧 ' + jitter +
    ' · 崩坏 ' + collapse + ' · 截尾窗 ' + f.trim_start_sec.toFixed(2) + '–' + f.trim_end_sec.toFixed(2) +
    ' s · seam_mse ' + seam + ' · ASMR 纯净度 ' + (a.has_audio === false ? '无音轨' :
      (score === null ? '未测 ' : score + '% ') + (a.mute_original ? '静音' : '保留'));
  readings.classList.toggle('bad', Boolean(a.mute_original) || Boolean(collapse));
  must(panel, '.purity').style.setProperty('--score', (score ?? 0) + '%');
  panel.hidden = false;
  must<HTMLButtonElement>(card, '[data-sheet]').hidden = false;
}
