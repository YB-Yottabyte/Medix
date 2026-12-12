import type { InferUIMessageChunk } from "ai";
import type { PerformanceTrace } from "./performance";
import {
  aggregateTimingStages,
  type ResponseTiming,
  stageLabels,
} from "./response-timing-data";
import type { ChatMessage } from "./types";

export function responseTimingSnapshot(
  trace: PerformanceTrace
): ResponseTiming {
  const snapshot = trace.snapshot();
  return {
    version: 1,
    requestId: trace.request_id,
    scope: "server_response",
    status: trace.failed ? "error" : "complete",
    totalMs: snapshot.total_ms,
    firstAnswerMs: trace.first_answer_ms,
    backendCalls: trace.backendTimings.length,
    backendDetailed: trace.backendTimings.some((call) =>
      call.some((stage) => stage.name !== "backend_headers")
    ),
    stages: aggregateTimingStages([
      ...snapshot.spans
        .filter((span) => Object.hasOwn(stageLabels, span.name))
        .map((span) => ({
          layer: "nextjs" as const,
          name: span.name,
          durationMs: span.duration_ms,
          calls: 1,
          errors: span.status === "error" ? 1 : 0,
        })),
      ...trace.backendTimings.flat(),
    ]),
  };
}

/** Append before SSE [DONE], after generation, merged streams and response saving.
 * A data part is tied to this assistant message, not a shared/global timer.
 */
export function withResponseTiming(
  stream: ReadableStream<InferUIMessageChunk<ChatMessage>>,
  trace: PerformanceTrace | undefined,
  saveTiming?: (timing: ResponseTiming) => Promise<void>
): ReadableStream<InferUIMessageChunk<ChatMessage>> {
  if (!trace) {
    return stream;
  }
  return stream.pipeThrough(
    new TransformStream({
      transform(chunk, controller) {
        if (chunk.type === "text-delta" && chunk.delta.length > 0) {
          trace.first_answer_ms ??= trace.elapsed();
        }
        if (chunk.type === "error" || chunk.type === "abort") {
          trace.failed = true;
        }
        controller.enqueue(chunk);
      },
      async flush(controller) {
        const timing = responseTimingSnapshot(trace);
        try {
          await saveTiming?.(timing);
        } catch {
          // Optional research metadata must never break a medical response.
          console.warn("Response timing could not be saved");
        }
        controller.enqueue({
          type: "data-performance",
          id: trace.request_id,
          data: timing,
        });
      },
    })
  );
}
