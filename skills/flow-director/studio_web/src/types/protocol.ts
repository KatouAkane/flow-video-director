/** Local Studio wire shapes. The authenticated Python server is authoritative. */
export type NormPoint = [number, number];
export type NormAnchor = NormPoint | [number, number, number];
export type NormRect = [number, number, number, number];

export const POST_JOB_ACTIONS = ["rig-preview", "clean-patch", "close-loop", "extract-tail",
  "arc-lock", "render-pack", "making-of"] as const;
export const JOB_ACTIONS = [...POST_JOB_ACTIONS, "qa", "preview", "assemble", "export-draft"] as const;
export type JobAction = (typeof JOB_ACTIONS)[number];
export type ShotJobAction = Exclude<(typeof POST_JOB_ACTIONS)[number], "arc-lock" | "making-of">;
export type BoardAction = JobAction | "approve" | "watermark";
export type DockAction = "approve" | "preview" | "assemble" | "making-of" | "export-draft";

export type MediaKind = "media" | "sheet" | "relay" | "preview" | "making-of";
export type MediaVariant = "raw" | "processed" | "wireframe";

export type CloudAction = "connect" | "disconnect" | "teardown" | "export-bundle";
export type CloudRequest =
  | { action: "connect"; remote_url: string; token: string }
  | { action: Exclude<CloudAction, "connect"> };
export interface CloudStatus {
  connected: boolean;
  listen_url?: string | null;
  remote_host?: string | null;
  gpu_tier?: string;
  drive_synced?: boolean;
}

export interface Gate2Report {
  frames: {
    frame_displacements?: number[];
    jitter_frame_indices?: number[];
    collapse_frame_indices?: number[];
    seam_mse?: number | null;
    loop_seamless?: boolean;
    best_start_frame: number;
    best_end_frame: number;
    trim_start_sec: number;
    trim_end_sec: number;
  };
  audio: { has_audio?: boolean; tonal_contamination_score?: number | null; mute_original: boolean };
}

export interface QuoteSummary {
  total_flow_credits: number;
  total_cny: number;
  total_usd: number;
  requires_double_confirm: boolean;
  can_proceed: boolean;
  pool_ratio_pct: number | null;
}

export interface ShotStatus {
  shot_id: string;
  inbox: boolean;
  processed: boolean;
  character_id: string | null;
  palette_hex: Record<string, string>;
  can_patch: boolean;
  relay_tail: boolean;
  arc_anchor_norm: NormAnchor | null;
  wireframe?: boolean;
  media_key?: string;
  qa?: Gate2Report;
}

export interface StudioState {
  shots: ShotStatus[];
  quote: QuoteSummary;
  active_job: StudioJob | Pack04Job;
}

export interface SaveReceipt {
  saved: boolean;
  quote: QuoteSummary;
}

export interface JobOutput {
  path?: string;
}
export type JobResult = JobOutput | Gate2Report;
export type BoardResult = JobResult | SaveReceipt;

interface JobBase {
  job_id: string;
  action: JobAction;
  stage?: string;
  progress_pct?: number;
}
export type RunningJob = JobBase & { status: "running"; result?: null; error?: null };
export type ActiveJob = RunningJob
  | (JobBase & { status: "succeeded"; result: JobResult; error: null })
  | (JobBase & { status: "failed"; result: null; error: string });
// Response-only Pack_04 jobs. Never include this action in JOB_ACTIONS.
export const PACK04_NAMES = ["preview.mp4", "lyrics.srt", "preview.json"] as const;
export type Pack04Name = (typeof PACK04_NAMES)[number];
export type Pack04Receipt = { status: "published"; pack_id: "pack_04_anime_book_pv";
  durability_confirmed: boolean; artifacts: Record<Pack04Name, string> };
export type Pack04Job = { job_id: string; action: "pack04"; progress_pct?: number } & (
  { status: "running"; result?: null; error?: null }
  | { status: "succeeded"; result: Pack04Receipt; error: null }
  | { status: "failed"; result: null; error: string });
export type StudioJob = ActiveJob | {
  status: "idle"; job_id: null; action: null; stage: "idle"; progress_pct: 0; result: null; error: null;
};

export interface ActionInputs {
  approve: { double_confirmed?: true };
  watermark: { shot_id: string; watermark_box_norm: NormRect };
  "arc-lock": { shot_id: string; arc_anchor_norm: NormAnchor };
  "rig-preview": { shot_id: string };
  "clean-patch": { shot_id: string };
  "close-loop": { shot_id: string };
  "extract-tail": { shot_id: string; bind_next_shot?: true };
  "render-pack": { shot_id: string };
  "making-of": { reference_shot_id?: string };
  qa: { shot_id: string };
  preview: Record<string, never>;
  assemble: Record<string, never>;
  "export-draft": Record<string, never>;
}

export type ResultFor<A extends BoardAction> = A extends "approve" | "watermark" ? SaveReceipt
  : A extends "qa" ? Gate2Report : JobOutput;
export type RunAction = <A extends BoardAction>(action: A, data: ActionInputs[A],
  onSuccess: (result: ResultFor<A>) => void | Promise<void>) => Promise<void>;

export function isShotJobAction(value: string | undefined): value is ShotJobAction {
  return value === "rig-preview" || value === "clean-patch" || value === "close-loop"
    || value === "extract-tail" || value === "render-pack";
}

export function isDockAction(value: string | undefined): value is DockAction {
  return value === "approve" || value === "preview" || value === "assemble"
    || value === "making-of" || value === "export-draft";
}

export function isCloudAction(value: string | undefined): value is CloudAction {
  return value === "connect" || value === "disconnect" || value === "teardown" || value === "export-bundle";
}
