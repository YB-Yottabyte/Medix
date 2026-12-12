/** Public timing contract: numeric metrics only, never prompts or model payloads. */
import { z } from "zod";

export const stageLabels: Record<string, string> = {
  "chat.request_decode": "Request decoding",
  "chat.message_validation": "Input validation",
  "chat.session": "Session lookup",
  "chat.history_lookup": "Conversation lookup",
  "chat.history_load": "Conversation loading",
  "chat.create": "Conversation creation",
  "chat.persistence": "Response saving",
  "chat.title_persistence": "Title saving",
  "routing.capabilities": "Model capabilities",
  "routing.contextualization": "Conversation routing",
  "routing.context_rewrite": "Context-aware query rewriting",
  "backend.round_trip": "Backend round trip (including network)",
  "response.composition": "Answer composition (including child stages)",
  "response.reference_selection": "Medical reference selection",
  "response.evidence_selection": "Evidence relevance assessment",
  "response.generation": "Answer generation",
  "response.verification": "Answer verification",
  "response.claim_parse": "Claim parsing",
  "response.verification_parse": "Verification parsing",
  "response.conversational": "Conversational generation",
  "response.general_generation": "General answer generation",
  "response.progressive_delivery": "Progressive answer writing",
  backend_headers: "Backend processing to response headers",
  "qa.total": "Backend question answering (including child stages)",
  "safety.triage": "Safety triage",
  "vision.total": "Image analysis (including child stages)",
  "vision.preprocess": "Image preprocessing",
  "evidence.pipeline": "Evidence pipeline (including child stages)",
  "evidence.alternative": "Alternative evidence search",
  "retrieval.transcript": "Transcript retrieval",
  "retrieval.metadata": "Video catalog retrieval",
  "transcript.load": "Transcript loading",
  "localization.multimodal": "Multimodal localization (including child stages)",
  "localization.transcript": "Transcript window localization",
  "localization.window_features": "Window feature preparation",
  "model.text_embedding": "Text embeddings (including cache lookup)",
  "model.text_embedding_inference": "Text embedding inference",
  "model.clip_similarity": "CLIP similarity scoring",
  "evidence.extract": "Evidence extraction (including child stages)",
  "evidence.transcript": "Transcript extraction",
  "evidence.frames": "Evidence frame extraction",
  "evidence.clip": "Evidence clip preparation",
  "video.frames": "Frame sampling",
  "video.frame_decode": "Frame decoding",
  "video.clip_extract": "Video clip extraction",
  "video.resolve": "Video resolution/cache lookup",
  "video.download": "On-demand video download",
  "generation.structured": "Structured backend generation",
  "generation.local_structured": "Local structured generation",
  "model.voyager": "Voyager model inference",
  "model.local_provider": "Local model inference",
  "generation.grounding_validation": "Backend grounding validation",
};

export const timingStageSchema = z.object({
  layer: z.enum(["nextjs", "fastapi"]),
  name: z.string().refine((name) => Object.hasOwn(stageLabels, name)),
  durationMs: z.number().finite().nonnegative(),
  calls: z.number().int().positive(),
  errors: z.number().int().nonnegative(),
});
export type TimingStage = z.infer<typeof timingStageSchema>;

export const responseTimingSchema = z.object({
  version: z.literal(1),
  requestId: z.string().regex(/^[a-fA-F0-9-]{16,36}$/),
  scope: z.literal("server_response"),
  status: z.enum(["complete", "error"]),
  totalMs: z.number().finite().nonnegative(),
  firstAnswerMs: z.number().finite().nonnegative().nullable(),
  backendCalls: z.number().int().nonnegative(),
  backendDetailed: z.boolean(),
  stages: z.array(timingStageSchema),
});
export type ResponseTiming = z.infer<typeof responseTimingSchema>;

export function formatTiming(ms: number): string {
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(2)} s`;
}

/** Accept known numeric metrics only; unknown header text never reaches the UI. */
export function parseBackendTimings(header: string): TimingStage[] {
  const stages: TimingStage[] = [];
  for (const entry of header.slice(0, 12_000).split(",")) {
    const [rawName, ...parameters] = entry.trim().split(";");
    if (!Object.hasOwn(stageLabels, rawName)) {
      continue;
    }
    const params = new Map(
      parameters.map((p) => {
        const [key, value] = p.trim().split("=");
        return [key, value];
      })
    );
    if (!params.has("dur")) {
      continue;
    }
    const numeric = /^\d+(?:\.\d+)?$/;
    const rawDuration = params.get("dur") ?? "";
    if (!numeric.test(rawDuration)) {
      continue;
    }
    const result = timingStageSchema.safeParse({
      layer: "fastapi",
      name: rawName,
      durationMs: Number(rawDuration),
      calls: params.has("count") ? Number(params.get("count")) : 1,
      errors: params.has("errors") ? Number(params.get("errors")) : 0,
    });
    if (result.success) {
      stages.push(result.data);
    }
  }
  return stages;
}

/** Preserve missing stages; aggregate retries, never sum stages into a total. */
export function aggregateTimingStages(stages: TimingStage[]): TimingStage[] {
  const grouped = new Map<string, TimingStage>();
  for (const stage of stages) {
    if (!Object.hasOwn(stageLabels, stage.name)) {
      continue;
    }
    const key = `${stage.layer}:${stage.name}`;
    const previous = grouped.get(key);
    grouped.set(
      key,
      previous
        ? {
            ...previous,
            durationMs: previous.durationMs + stage.durationMs,
            calls: previous.calls + stage.calls,
            errors: previous.errors + stage.errors,
          }
        : { ...stage }
    );
  }
  return [...grouped.values()];
}
