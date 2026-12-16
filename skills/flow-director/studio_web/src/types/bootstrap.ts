import type { NormAnchor, NormPoint, NormRect, ShotJobAction } from "./protocol.js";

export const BOOTSTRAP_ID = "flow-board-state";

export interface BoardMonitorState {
  width: number;
  height: number;
  previewInDom: boolean;
  placeholder: { label: string; headline: string; subline: string; accentHex: string; slate: boolean };
  watermark: { box: NormRect } | null;
  arc: { target: NormPoint; anchor: NormAnchor; maxZoom: number } | null;
  hasPrevious: boolean;
}

export interface BoardShotState {
  index: number;
  id: string;
  kind: string;
  durationSec: number;
  candidates: number;
  textureClass: string;
  downloadLabel: string;
  lockFirstLast: boolean;
  pack: string;
  subtitle: string | null;
  prompt: string;
  promptBlocks: { label: string; value: string }[];
  continuity: {
    rig: { preset: string; fovDeg: number; sceneSource: string } | null;
    showPack: boolean;
    characterId: string | null;
    audioLeadSec: number;
    relayFromPrevTail: boolean;
  };
  hasWatermarkBox: boolean;
  cleanBaseConfigured: boolean;
  postActions: ShotJobAction[];
  monitor: BoardMonitorState;
}

export interface BoardBootstrap {
  schemaVersion: 1;
  studio: boolean;
  project: {
    id: string;
    title: string;
    mode: string;
    provider: string;
    aspectRatio: string;
    fps: number;
    targetResolution: string;
    resolutionLabel: string;
    durationSec: number;
  };
  quote: {
    monthlyPoolCredits: number;
    poolRatioPct: number | null;
    canProceed: boolean;
    requiresDoubleConfirm: boolean;
    totalFlowCredits: number;
    totalCny: number;
    totalUsd: number;
    markdown: string;
    items: { kind: string; shotId: string; model: string; modelLabel: string;
      candidates: number; flow: number; cny: number; usd: number }[];
  };
  colab: { localBridgePort: number };
  offlineCommands: string;
  shots: BoardShotState[];
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === "object" && !Array.isArray(value);

export function readBoardBootstrap(root: Document): BoardBootstrap {
  const script = root.querySelector<HTMLScriptElement>('script[type="application/json"]#' + BOOTSTRAP_ID);
  const value: unknown = JSON.parse(script?.textContent ?? "null");
  if (!isRecord(value) || value.schemaVersion !== 1 || typeof value.studio !== "boolean"
      || !isRecord(value.project) || typeof value.project.id !== "string"
      || !isRecord(value.quote) || typeof value.quote.canProceed !== "boolean"
      || typeof value.quote.requiresDoubleConfirm !== "boolean"
      || !Array.isArray(value.shots) || value.shots.some((shot, index) =>
        !isRecord(shot) || shot.index !== index || typeof shot.id !== "string")) {
    throw new Error("Unsupported Flow board bootstrap");
  }
  // Python validates the plan and supplies the full metadata. The browser only
  // hydrates its corresponding SSR elements; it doesn't build HTML from these strings.
  return value as unknown as BoardBootstrap;
}
