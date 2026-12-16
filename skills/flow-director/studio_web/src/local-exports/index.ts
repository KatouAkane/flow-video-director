import { PACK04_NAMES } from "../types/protocol.js";
import type { StudioClient } from "../job-drawer/client.js";

const id = (v: unknown): v is string => typeof v === "string" && /^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$/.test(v);
const sha = (v: unknown): v is string => typeof v === "string" && /^[a-f0-9]{64}$/.test(v);
const lowerHex = (v: unknown, n: number): v is string => typeof v === "string" && v.length === n && /^[a-f0-9]+$/.test(v);
const record = (v: unknown): Record<string, unknown> | null => v !== null && typeof v === "object" && !Array.isArray(v)
  ? v as Record<string, unknown> : null;
const count = (v: unknown, max: number): v is number => typeof v === "number" && Number.isSafeInteger(v) && v >= 0 && v <= max;
const bad = (): never => { throw new Error("invalid_local_response"); };

type Quote = { intent: string; revision: string; credits: number | null; high: boolean; ready: boolean };
type Review = { correlation: string; snapshot: string; deadline: number; label: string; inputs: number };

function reviewQuote(value: unknown, selected: string[]): Quote {
  const o = record(value);
  if (!o || !id(o.intent) || !sha(o.revision) || typeof o.requires_second_confirmation !== "boolean"
      || typeof o.available_for_local_confirmation !== "boolean" || !Array.isArray(o.rows)
      || o.rows.length !== selected.length || !Array.isArray(o.blockers)
      || (o.flow_credits !== null && !count(o.flow_credits, 64_000_000_000))
      || o.cny_fen !== 0 || o.usd_cents !== null) return bad();
  const remaining = new Set(selected);
  for (const row of o.rows) {
    const r = record(row);
    if (!r || !id(r.shot_id) || !remaining.delete(r.shot_id) || r.mode !== "veo_ingredients"
        || r.provider_tier !== "tier3_commercial_hero" || r.currency !== "flow_credits") return bad();
  }
  return { intent: o.intent, revision: o.revision, credits: o.flow_credits, high: o.requires_second_confirmation,
    ready: o.available_for_local_confirmation && o.flow_credits !== null && o.blockers.length === 0 };
}

function readReview(value: unknown): Review {
  const o = record(value);
  if (!o || o.status !== "review_only" || o.pack_id !== "pack_04_anime_book_pv" || o.asset_bytes_verified !== false
      || !lowerHex(o.review_id, 32) || !sha(o.snapshot_sha256) || !count(o.input_count, 32)
      || o.expires_in_seconds !== 180 || !Array.isArray(o.artifacts) || o.artifacts.length !== PACK04_NAMES.length
      || PACK04_NAMES.some(name => !(o.artifacts as unknown[]).includes(name))) return bad();
  const label = o.profile === "landscape_60" ? "横屏 60 fps" : o.profile === "portrait_50" ? "竖屏 50 fps" : bad();
  return { correlation: o.review_id, snapshot: o.snapshot_sha256, deadline: performance.now() + 180_000,
    label, inputs: o.input_count };
}

export function bindLocalExports(root: Document, client: StudioClient, shotIds: string[], legacyBusy: () => boolean,
  lockLegacy: (locked: boolean) => void): void {
  const panel = root.querySelector<HTMLElement>("#flow-local-exports");
  const view = root.defaultView;
  if (!panel || !view || !client.enabled) return;
  const pvPlan = panel.dataset.pvPlan;
  const f1Enabled = panel.dataset.f1 === "1";
  const pvEnabled = typeof pvPlan === "string" && /^[a-z][a-z0-9_-]{0,31}$/.test(pvPlan);
  if (!f1Enabled && !pvEnabled) return;
  const api = client.localExports;
  let busy = false;
  let active = true;
  let refreshF1: () => void = () => {};
  let refreshPv: () => void = () => {};
  view.addEventListener("pagehide", () => { active = false; }, { once: true });
  const refresh = () => { refreshF1(); refreshPv(); };
  function element<K extends keyof HTMLElementTagNameMap>(parent: HTMLElement, tag: K, label = ""): HTMLElementTagNameMap[K] {
    const e = root.createElement(tag);
    e.textContent = label;
    parent.append(e);
    return e;
  }
  function status(parent: HTMLElement, lane: string): HTMLOutputElement {
    const out = element(parent, "output");
    out.dataset.localView = lane;
    out.setAttribute("role", "status");
    return out;
  }
  const set = (out: HTMLElement, state: string, text: string) => {
    out.dataset.localState = state;
    out.textContent = text;
  };
  function button(parent: HTMLElement, action: string, label: string, run: () => void): HTMLButtonElement {
    const b = element(parent, "button", label);
    b.type = "button";
    b.dataset.localAction = action;
    b.addEventListener("click", event => { if (event.isTrusted && !b.disabled) run(); });
    return b;
  }
  async function run(out: HTMLOutputElement, fail: () => void, task: () => Promise<void>): Promise<void> {
    if (!active || busy || legacyBusy()) return;
    busy = true;
    refresh();
    try { await task(); }
    catch {
      fail();
      set(out, "error", "本地操作未完成。请重新查看当前状态，不会自动重试。");
    } finally { busy = false; refresh(); }
  }

  if (f1Enabled) {
    const group = element(panel, "fieldset");
    element(group, "legend", "Flow Ingredients · 本地草案");
    const label = element(group, "label", "选择镜头");
    const select = element(label, "select");
    select.dataset.f1Selection = "1";
    select.multiple = true;
    select.size = 3;
    const choices = new Set(shotIds.filter(id));
    for (const shot of choices) {
      const option = element(select, "option", shot);
      option.value = shot;
    }
    const out = status(group, "f1");
    set(out, "idle", "Veo 3.1 Lite Ingredients · 720p · 8 秒。仅生成离线 ZIP，不上传或扣费。");
    let q: Quote | null = null;
    let challenge: string | undefined;
    let phase: "idle" | "quoted" | "high" | "approved" = "idle";
    const clear = () => { q = null; challenge = undefined; phase = "idle"; };
    select.addEventListener("change", () => { clear(); set(out, "idle", "镜头已更改，请先预览报价。"); refresh(); });

    const preview = button(group, "f1-preview", "预览报价", () => void run(out, clear, async () => {
      const selected = Array.from(select.selectedOptions, o => o.value);
      clear();
      if (selected.length < 1 || selected.length > 16 || selected.some(v => !choices.has(v))) return bad();
      const next = reviewQuote(await api.f1Preview(selected), selected);
      q = next;
      if (!next.ready) { set(out, "blocked", "当前报价或预算未核准，不能确认或导出。"); return; }
      phase = "quoted";
      set(out, "quoted", "预计上限 " + next.credits + " Flow 积分（尚未扣费）。请确认此本地打包报价。");
    }));
    const confirm = (second: boolean) => void run(out, clear, async () => {
      const current = q;
      if (!current || !current.ready || (second ? phase !== "high" || !challenge : phase !== "quoted")) return bad();
      const result = record(await api.f1Confirm(current.intent, current.revision, second ? challenge : undefined));
      if (!result || result.intent !== current.intent || result.revision !== current.revision) return bad();
      if (!second && current.high) {
        if (result.status !== "high_confirmation_required" || !id(result.challenge)) return bad();
        challenge = result.challenge;
        phase = "high";
        set(out, "high", "已超过当前单次阈值，请单独再次确认。");
        return;
      }
      if (result.status !== "approved_for_local_pack") return bad();
      challenge = undefined;
      phase = "approved";
      set(out, "approved", "只批准了本地打包。可点击下方按钮导出一次。");
    });
    const primary = button(group, "f1-confirm", "确认报价", () => confirm(false));
    const high = button(group, "f1-high", "再次确认高额报价", () => confirm(true));
    const download = button(group, "f1-zip", "下载本地 Ingredients ZIP", () => void run(out, clear, async () => {
      const current = q;
      if (!current || phase !== "approved") return bad();
      clear();
      const blob = await api.f1Download(current.intent, current.revision);
      if (!active) return;
      const src = URL.createObjectURL(blob);
      const a = root.createElement("a");
      a.download = "flow_ingredients.zip";
      a.href = src;
      a.hidden = true;
      try { root.body.append(a); a.click(); }
      finally { a.remove(); view.setTimeout(() => URL.revokeObjectURL(src), 1500); }
      set(out, "downloaded", "已交付本地 ZIP。此确认已用完。");
    }));
    refreshF1 = () => {
      select.disabled = busy;
      preview.disabled = busy || select.selectedOptions.length < 1 || select.selectedOptions.length > 16;
      primary.disabled = busy || phase !== "quoted";
      high.disabled = busy || phase !== "high";
      high.hidden = phase !== "high";
      download.disabled = busy || phase !== "approved";
    };
  }

  if (pvEnabled && pvPlan !== undefined) {
    const group = element(panel, "fieldset");
    element(group, "legend", "Pack_04 · 本地预演");
    const out = status(group, "pv");
    set(out, "idle", "请先查看已配置的本地方案。不会上传素材。");
    const list = element(group, "ul");
    let current: Review | null = null;
    const clear = () => { current = null; list.replaceChildren(); };
    const review = button(group, "pv-review", "查看本地方案", () => void run(out, clear, async () => {
      clear();
      const ready = readReview(await api.pvReview(pvPlan));
      current = ready;
      set(out, "reviewed", ready.label + "，" + ready.inputs + " 个输入。该预审尚未验证素材字节，确认后才本地生成。");
      for (const name of PACK04_NAMES) element(list, "li", name);
    }));
    const publish = button(group, "pv-confirm", "确认生成本地预演", () => void run(out, clear, async () => {
      const reviewed = current;
      clear();
      if (!reviewed || performance.now() >= reviewed.deadline) {
        set(out, "expired", "预审已过期，请重新查看本地方案。");
        return;
      }
      const issued = record(await api.pvMaterialize(pvPlan, reviewed.correlation, reviewed.snapshot));
      if (!issued || issued.action !== "pack04" || issued.status !== "running" || !lowerHex(issued.job_id, 24)) return bad();
      const jobId = issued.job_id;
      const deadline = performance.now() + 120_000;
      lockLegacy(true);
      try {
        set(out, "running", "正在核对本地素材并生成预演。");
        while (active && performance.now() < deadline) {
          const job = record(await api.pvJob(jobId));
          if (!job || job.job_id !== jobId || job.action !== "pack04") return bad();
          if (job.status === "failed") return bad();
          if (job.status === "succeeded") {
            const receipt = record(job.result), files = record(receipt?.artifacts);
            if (!receipt || receipt.status !== "published" || receipt.pack_id !== "pack_04_anime_book_pv"
                || typeof receipt.durability_confirmed !== "boolean" || !files || Object.keys(files).length !== PACK04_NAMES.length
                || !PACK04_NAMES.every(name => sha(files[name]))) return bad();
            // Fixed name plus hash only, with no source path or media link.
            for (const name of PACK04_NAMES) element(list, "li", name + " · " + files[name]);
            set(out, receipt.durability_confirmed ? "published" : "durability-unconfirmed", receipt.durability_confirmed
              ? "本地预演已生成。下方仅显示文件名和 SHA-256。" : "本地预演已发布，但未确认持久化，请先检查。");
            return;
          }
          if (job.status !== "running") return bad();
          await new Promise<void>(resolve => view.setTimeout(resolve, 250));
        }
        if (active) set(out, "timeout", "本地作业仍可能运行，请检查状态。不会自动重试。");
      } finally { lockLegacy(false); }
    }));
    refreshPv = () => { review.disabled = busy; publish.disabled = busy || current === null; };
  }
  panel.hidden = false;
  refresh();
}
