// Human labels and badge colours for generation and clip states.

const LABELS: Record<string, [string, string]> = {
  // generation states
  queued: ["Queued", "busy"],
  running: ["Running", "busy"],
  completed: ["Completed", "ok"],
  partial: ["Partly done", "warn"],
  empty: ["No clips found", "warn"],
  failed: ["Failed", "bad"],
  cancelled: ["Cancelled", ""],
  // clip states
  packaging: ["Preparing", "busy"],
  rendering: ["Rendering", "busy"],
  ready: ["Ready", "ok"],
  needs_attention: ["Check warnings", "warn"],
};

export function statusLabel(state: string): { label: string; tone: string } {
  const [label, tone] = LABELS[state] ?? [state, ""];
  return { label, tone };
}

const STAGES: Record<string, string> = {
  ingest: "Downloading audio and chat",
  analyze: "Finding the best moments",
  transcribe: "Transcribing",
  package: "Fetching video and laying out clips",
  render: "Rendering clips",
  export: "Exporting clips",
  queued: "Waiting for the worker",
  cancelling: "Cancelling: stopping the running step",
  done: "Done",
};

export function stageLabel(stage: string): string {
  return STAGES[stage] ?? stage;
}

/** One line for a step that ended failed or interrupted (a worker that stopped mid-step). */
export function failureLine(e: { stage: string; code: string | null; message: string | null }): string {
  if (e.code === "interrupted") {
    return `${stageLabel(e.stage)} was interrupted: the worker stopped during this step. Retry runs it again.`;
  }
  return `${stageLabel(e.stage)} failed: ${e.message ?? e.code}`;
}
