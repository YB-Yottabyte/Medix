import assert from "node:assert/strict";
import test from "node:test";
import type { ChatMessage } from "../../lib/types";
import { getVerifiedVoiceAnswer } from "../../lib/voice-answer";

test("voice mode reads a cited, verified procedure answer", () => {
  const message = {
    id: "assistant-1",
    role: "assistant",
    parts: [
      {
        type: "tool-searchProcedure",
        state: "output-available",
        output: { status: "answered", answerable: true },
      },
      { type: "text", text: "Apply direct pressure. [0:12–0:20]" },
    ],
  } as ChatMessage;

  assert.equal(
    getVerifiedVoiceAnswer(message),
    "Apply direct pressure. [0:12–0:20]"
  );
});

test("voice mode does not read unverified or unsupported text", () => {
  const message = {
    id: "assistant-2",
    role: "assistant",
    parts: [{ type: "text", text: "Unverified instruction" }],
  } as ChatMessage;

  assert.equal(getVerifiedVoiceAnswer(message), null);
});
