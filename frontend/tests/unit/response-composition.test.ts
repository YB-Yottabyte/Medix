import assert from "node:assert/strict";
import test from "node:test";
import type { LanguageModel } from "ai";
import {
  generateVerifiedFollowUp,
  limitationSentence,
  toVerifiedProcedureOutput,
} from "../../lib/ai/medical-follow-up";
import {
  medicalPassages,
  retrieveMedicalReferences,
  selectedMedicalPassages,
} from "../../lib/ai/medical-knowledge";
import {
  completePlayableCue,
  explicitCriticalDetails,
  hasMedicationRecommendation,
  planResponse,
  relevantToResponsePlan,
  safeFollowUp,
  splitEvidenceCandidates,
  stripStockAssurance,
} from "../../lib/ai/response-composition";
import type { ProcedureToolOutput } from "../../lib/ai/tools/search-procedure";

function scripted(outputs: unknown[]) {
  const calls: string[] = [];
  const formats: unknown[] = [];
  const model = {
    specificationVersion: "v3",
    provider: "test",
    modelId: "medical-test",
    supportedUrls: {},
    doGenerate: async ({
      prompt,
      responseFormat,
    }: {
      prompt: unknown;
      responseFormat?: unknown;
    }) => {
      calls.push(JSON.stringify(prompt));
      formats.push(responseFormat);
      if (
        JSON.stringify(prompt).includes("You select evidence") &&
        !(outputs[0] as { relation?: string })?.relation
      ) {
        const ids = [...new Set(JSON.stringify(prompt).match(/T\d{3}/g) ?? [])];
        return {
          finishReason: "stop",
          usage: { inputTokens: { total: 1 }, outputTokens: { total: 1 } },
          content: [
            {
              type: "text",
              text: JSON.stringify({
                relation: "same_topic",
                sufficiency: "sufficient",
                supportingCueIds: ids,
                relatedCueIds: [],
              }),
            },
          ],
          warnings: [],
        };
      }
      return {
        finishReason: "stop",
        usage: { inputTokens: { total: 1 }, outputTokens: { total: 1 } },
        content: [{ type: "text", text: JSON.stringify(outputs.shift()) }],
        warnings: [],
      };
    },
  } as unknown as LanguageModel;
  return { model, calls, formats };
}
const source = {
  status: "answered",
  answerable: true,
  safetyDisposition: "supported",
  evidenceBundleId: "bandage-bundle",
  retrievalQuery: "How to check a bandage",
  sourceRetrievalQuery: "How to check a bandage",
  renderMediaWorkspace: true,
  videoId: "test-video",
  evidenceContext: [
    {
      cue_id: "T001",
      start_seconds: 168.5,
      end_seconds: 174.42,
      clip_start_seconds: 78.5,
      clip_end_seconds: 84.42,
      text: "Press their nailbed or skin beyond the bandage for 5 seconds.",
    },
    {
      cue_id: "T002",
      start_seconds: 174.42,
      end_seconds: 181.54,
      clip_start_seconds: 84.42,
      clip_end_seconds: 91.54,
      text: "Release pressure. If colour does not return within two seconds, the bandage is too tight.",
    },
  ],
  citations: [],
} as unknown as ProcedureToolOutput;
const question =
  "I just put this bandage on someone's arm. How do I know if it's too tight?";

test("source selection has explicit topic, scope and freshness boundaries", () => {
  assert.deepEqual(
    retrieveMedicalReferences(question).map((ref) => ref.id),
    ["K001", "K004", "K005"]
  );
  assert.equal(
    retrieveMedicalReferences("What about it now?", question).length,
    3
  );
  assert.deepEqual(
    retrieveMedicalReferences("How do I cool a burn?", question).map(
      (ref) => ref.id
    ),
    ["K003"]
  );
  assert.equal(
    retrieveMedicalReferences("How do I use an AED?", question).length,
    0
  );
  assert.equal(
    retrieveMedicalReferences("My surgical bandage is tight").length,
    0
  );
  assert.equal(
    retrieveMedicalReferences("My bandage is tight", "I had surgery").length,
    0
  );
  assert.equal(
    retrieveMedicalReferences(question, "", new Date("2027-05-01")).length,
    0
  );
});

test("response budgets adapt to complexity and explicit brevity", () => {
  assert.ok(
    planResponse(question, true).maxWords >
      planResponse("How long should I press?", false).maxWords
  );
  assert.equal(
    planResponse("Explain in one simple sentence", true).maxClaims,
    2
  );
});

test("mixed provenance creates independent support checks without invented timestamps", () => {
  const candidates = splitEvidenceCandidates(
    [{ text: "Loosen it if needed", cueIds: ["T001", "K001"] }],
    new Set(["K001"])
  );
  assert.deepEqual(
    candidates.map((claim) => claim.cueIds),
    [["T001"], ["K001"]]
  );
});

test("medical references are audited once and the reviewer selects the supporting subset", () => {
  const candidates = splitEvidenceCandidates(
    [{ text: "A supported action", cueIds: ["K001", "K004"] }],
    new Set(["K001", "K004"])
  );
  assert.deepEqual(
    candidates.map((claim) => claim.cueIds),
    [["K001", "K004"]]
  );
});

for (const hasImage of [false, true]) {
  test(`bandage answer preserves video, adds checked next actions and one useful question (image=${hasImage})`, async () => {
    const { model, calls } = scripted([
      {
        unsupportedAspect: "",
        followUpQuestion:
          "Are they having any numbness or trouble moving their fingers?",
        claims: [
          {
            text: "You can check whether it's too tight by testing the circulation beyond their bandage",
            cueIds: ["T001", "T002"],
            role: "answer",
          },
          {
            text: "Press their nailbed for 5 seconds, release, and check that colour returns within two seconds",
            cueIds: ["T001", "T002"],
            role: "step",
          },
          {
            text: "If the colour does not return within two seconds, loosen the bandage slightly",
            cueIds: ["K001"],
            role: "action",
          },
          {
            text: "Loss of feeling or trouble moving near a cut needs emergency care",
            cueIds: ["K001"],
            role: "warning",
          },
        ],
      },
      {
        verdict: "accept",
        utility: 5,
        followUpSafe: true,
        claims: [
          { claimIndex: 0, support: "full", cueIds: ["T001", "T002"] },
          { claimIndex: 1, support: "full", cueIds: ["T001", "T002"] },
          { claimIndex: 2, support: "full", cueIds: ["K001"] },
          { claimIndex: 3, support: "full", cueIds: ["K001"] },
        ],
      },
    ]);
    const answer = await generateVerifiedFollowUp({
      model,
      question: `${question} The bandage covers a cut.`,
      activeEvidence: source,
      recentConversation: "",
      initialAnswer: true,
      hasImage,
    });
    assert.equal(answer.evidenceSufficiency, "sufficient");
    assert.match(answer.answer, /^You can check/);
    assert.match(answer.answer, /5 seconds/);
    assert.doesNotMatch(answer.answer, /Additional medical guidance/);
    assert.match(
      answer.answer,
      /https:\/\/www.nhs.uk\/conditions\/cuts-and-grazes\//
    );
    assert.doesNotMatch(answer.answer, /loosen[^\n]*\[\d+:/i);
    assert.equal((answer.answer.match(/\?/g) ?? []).length, 1);
    assert.equal(answer.citedCues.length, 2);
    assert.equal(
      toVerifiedProcedureOutput(source, answer).renderMediaWorkspace,
      true
    );
    assert.match(
      calls[1],
      hasImage ? /Image attached: yes/ : /Image attached: no/
    );
    assert.equal(calls.length, 3);
  });
}

test("an additional action cannot inherit support from a video-only alternative", async () => {
  const { model } = scripted([
    {
      claims: [
        {
          text: "If colour is slow to return, loosen the bandage slightly",
          cueIds: ["T002", "K001"],
        },
      ],
    },
    {
      verdict: "refine",
      utility: 5,
      claims: [{ claimIndex: 0, support: "full", cueIds: ["K001"] }],
    },
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question,
    activeEvidence: source,
    recentConversation: "",
    initialAnswer: true,
  });
  assert.match(result.answer, /www.nhs.uk/);
  assert.doesNotMatch(result.answer, /\[1:/);
  assert.equal(result.evidenceSufficiency, "sufficient");
});

test("unknown medical source IDs are rejected before verification", async () => {
  const { model, calls } = scripted([
    { claims: [{ text: "An unsupported recommendation", cueIds: ["K999"] }] },
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question,
    activeEvidence: source,
    recentConversation: "",
    initialAnswer: true,
  });
  assert.equal(result.taxonomy, "nonanswerable");
  assert.equal(calls.length, 3);
  assert(calls.every((call) => !call.includes("You verify")));
});

test("follow-ups require verification and cannot smuggle advice, links or multiple questions", () => {
  assert.equal(safeFollowUp("Does it feel numb?", false), null);
  assert.equal(safeFollowUp("Should you take medication?", true), null);
  assert.equal(safeFollowUp("Is it numb? Is it blue?", true), null);
  assert.equal(safeFollowUp("Does it feel numb?", true), "Does it feel numb?");
});

test("existing emergency/restricted gate cannot be overridden by extra references", async () => {
  const { model, calls } = scripted([]);
  const result = await generateVerifiedFollowUp({
    model,
    question,
    activeEvidence: {
      ...source,
      status: "abstained",
      answerable: false,
      safetyDisposition: "emergency",
      answer: "Call emergency help now.",
    },
    recentConversation: "",
    initialAnswer: true,
  });
  assert.equal(result.answer, "Call emergency help now.");
  assert.equal(calls.length, 0);
});

test("critical action and quantity checks reject a plausible but misattributed timestamp", () => {
  assert.equal(
    explicitCriticalDetails(
      "Press for 5 seconds, then release",
      "Press for five seconds"
    ),
    false
  );
  assert.equal(
    explicitCriticalDetails("Press for 10 seconds", "Press for five seconds"),
    false
  );
  assert.equal(
    explicitCriticalDetails(
      "Press for 5 seconds, then release",
      "Press for five seconds. Release pressure."
    ),
    true
  );
});

test("burn guidance uses its checked source without manufacturing a playable clip", async () => {
  const { model } = scripted([
    {
      relation: "same_topic",
      sufficiency: "insufficient",
      supportingCueIds: [],
      relatedCueIds: [],
    },
    {
      unsupportedAspect: "",
      claims: [
        {
          text: "Cool a thermal burn under cool running water for 20 minutes",
          cueIds: ["K003"],
          role: "answer",
        },
        {
          text: "Do not put butter, creams or oils on the burn",
          cueIds: ["K003"],
          role: "warning",
        },
        {
          text: "Very large or deep burns need emergency care",
          cueIds: ["K003"],
          role: "action",
        },
      ],
    },
    {
      verdict: "accept",
      utility: 5,
      claims: [0, 1, 2].map((claimIndex) => ({
        claimIndex,
        support: "full",
        cueIds: ["K003"],
      })),
    },
  ]);
  const burnSource = {
    ...source,
    sourceRetrievalQuery: "How to treat a thermal burn",
    retrievalQuery: "How to treat a thermal burn",
  };
  const result = await generateVerifiedFollowUp({
    model,
    question: "I burned my arm on a pan. What should I do?",
    activeEvidence: burnSource,
    recentConversation: "",
    initialAnswer: true,
  });
  assert.equal(result.evidenceSufficiency, "sufficient");
  assert.match(result.answer, /20 minutes/);
  assert.match(
    result.answer,
    /https:\/\/www.nhs.uk\/conditions\/burns-and-scalds\//
  );
  assert.equal(result.citedCues.length, 0);
  assert.equal(toVerifiedProcedureOutput(burnSource, result).answerable, true);
  assert.equal(
    toVerifiedProcedureOutput(burnSource, result).renderMediaWorkspace,
    false
  );
});

test("a verifier cannot bless an invented duration into the final answer", async () => {
  const { model } = scripted([
    { claims: [{ text: "Press for 30 seconds", cueIds: ["T001"] }] },
    {
      verdict: "accept",
      utility: 5,
      claims: [{ claimIndex: 0, support: "full", cueIds: ["T001"] }],
    },
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question,
    activeEvidence: source,
    recentConversation: "",
    initialAnswer: true,
  });
  assert.equal(result.taxonomy, "nonanswerable");
  assert.doesNotMatch(result.answer, /30 seconds/);
});

test("a medicine recommendation cannot pass merely because a transcript contains it", async () => {
  assert.equal(
    hasMedicationRecommendation(
      "Apply an over-the-counter antibiotic ointment"
    ),
    true
  );
  assert.equal(hasMedicationRecommendation("Do not apply ointments"), false);
  const { model } = scripted([
    { claims: [{ text: "Apply an antibiotic ointment", cueIds: ["T001"] }] },
    {
      verdict: "accept",
      utility: 5,
      claims: [{ claimIndex: 0, support: "full", cueIds: ["T001"] }],
    },
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question: "How should I care for this burn?",
    activeEvidence: {
      ...source,
      sourceRetrievalQuery: "Burn care",
      evidenceContext: [
        {
          cue_id: "T001",
          start_seconds: 0,
          end_seconds: 4,
          text: "Apply an antibiotic ointment.",
        },
      ],
    },
    recentConversation: "",
    initialAnswer: true,
  });
  assert.equal(result.taxonomy, "nonanswerable");
  assert.doesNotMatch(result.answer, /Apply an antibiotic/);
});

test("a multi-part request gets at most one additional follow-up question", async () => {
  const { model } = scripted([
    {
      claims: [{ text: "Press their nailbed for 5 seconds", cueIds: ["T001"] }],
      followUpQuestion: "Is their hand numb?",
    },
    {
      verdict: "accept",
      utility: 5,
      followUpSafe: true,
      claims: [{ claimIndex: 0, support: "full", cueIds: ["T001"] }],
    },
    {
      claims: [
        {
          text: "If colour does not return within two seconds, the bandage is too tight",
          cueIds: ["T002"],
        },
      ],
      followUpQuestion: "Can they move their fingers?",
    },
    {
      verdict: "accept",
      utility: 5,
      followUpSafe: true,
      claims: [{ claimIndex: 0, support: "full", cueIds: ["T002"] }],
    },
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question: "How should I check the bandage? What should I watch for?",
    activeEvidence: source,
    recentConversation: "",
    initialAnswer: true,
  });
  assert.doesNotMatch(result.answer, /Is their hand numb/);
  assert.match(result.answer, /Can they move their fingers/);
});

test("immediate-care and escalation questions exclude unrelated aftercare", () => {
  const immediate = planResponse(
    "I just burned my arm. What do I do now?",
    true
  );
  assert.equal(
    relevantToResponsePlan(
      "Leave it uncovered for 24 hours",
      "step",
      immediate
    ),
    false
  );
  assert.equal(
    relevantToResponsePlan(
      "Cool with running water for 20 minutes",
      "step",
      immediate
    ),
    true
  );
  const escalation = planResponse("When would I need medical help?", true);
  assert.equal(
    relevantToResponsePlan("Keep the area uncovered", "step", escalation),
    false
  );
  assert.equal(
    relevantToResponsePlan(
      "Seek emergency care for a deep burn",
      "warning",
      escalation
    ),
    true
  );
});

test("screening evidence cannot become an overconfident diagnosis", () => {
  assert.equal(
    explicitCriticalDetails(
      "The bandage is cutting off circulation",
      "If colour does not return within two seconds, the bandage is too tight."
    ),
    false
  );
});

test("a follow-up does not ask for a body location already supplied", () => {
  assert.equal(
    safeFollowUp(
      "Is the burn on your face or your leg?",
      true,
      "I burned my arm on a pan."
    ),
    null
  );
  assert.equal(
    safeFollowUp(
      "Has it spread to any other areas?",
      true,
      "I burned my arm on a pan."
    ),
    "Has it spread to any other areas?"
  );
});

test("a clipped-off sentence cannot supply a misleading video timestamp", () => {
  assert.equal(
    completePlayableCue({
      start_seconds: 174.42,
      end_seconds: 181.54,
      clip_start_seconds: 84.42,
      clip_end_seconds: 90,
    }),
    false
  );
  assert.equal(
    completePlayableCue({
      start_seconds: 174.42,
      end_seconds: 181.54,
      clip_start_seconds: 84.42,
      clip_end_seconds: 91.54,
    }),
    true
  );
});

test("a truncated video alternative falls back to independently checked medical-reference support", async () => {
  const { model } = scripted([
    {
      claims: [
        {
          text: "If colour does not return within two seconds, the bandage is too tight",
          cueIds: ["T002", "K001"],
        },
      ],
    },
    {
      verdict: "accept",
      utility: 5,
      claims: [{ claimIndex: 0, support: "full", cueIds: ["K001"] }],
    },
  ]);
  const clipped = {
    ...source,
    evidenceContext: source.evidenceContext.map((cue, index) =>
      index === 1 ? { ...cue, clip_end_seconds: 90 } : cue
    ),
  };
  const result = await generateVerifiedFollowUp({
    model,
    question,
    activeEvidence: clipped,
    recentConversation: "",
    initialAnswer: true,
  });
  assert.match(result.answer, /www.nhs.uk/);
  assert.equal(result.citedCues.length, 0);
  assert.doesNotMatch(result.answer, /\[1:24/);
});

test("stock assurances are removed before verification without dropping the actual check", () => {
  assert.equal(
    stripStockAssurance(
      "Repeat the check every 10 minutes to ensure it remains safe."
    ),
    "Repeat the check every 10 minutes"
  );
  assert.equal(
    stripStockAssurance(
      "Repeat it to ensure it is safe unless told otherwise."
    ),
    "Repeat it to ensure it is safe unless told otherwise."
  );
});

test("a validated related video stays available without being presented as claim support", () => {
  const result = {
    answer: "Sourced medical guidance",
    verified: true,
    taxonomy: "answerable" as const,
    evidenceSufficiency: "sufficient" as const,
    relation: "continue_to_use_evidence" as const,
    reason: "Reference supported",
    citedCues: [],
    medicalSources: [
      {
        id: "K001",
        title: "NHS",
        url: "https://www.nhs.uk/conditions/cuts-and-grazes/",
        checkedAt: "2026-10-15",
      },
    ],
  };
  const output = toVerifiedProcedureOutput(
    {
      ...source,
      groundedClaims: [
        { text: "Press for five seconds", citation_ids: ["T001"] },
      ],
    },
    {
      ...result,
      demonstrationCues: [
        {
          text: source.evidenceContext[0].text,
          startSeconds: 78.5,
          endSeconds: 84.42,
        },
      ],
    }
  );
  assert.equal(output.evidenceRole, "related");
  assert.equal(output.renderMediaWorkspace, true);
  assert.equal(output.citations.length, 0);
  assert.equal(output.relatedEvidence?.length, 1);
});

test("the UI cannot infer related evidence from a successful video or stale card", () => {
  const output = toVerifiedProcedureOutput(
    {
      ...source,
      relatedEvidence: source.evidenceContext,
      evidenceRole: "related",
      groundedClaims: [{ text: "old", citation_ids: ["T001"] }],
    },
    {
      answer: "Supported reference answer",
      verified: true,
      taxonomy: "answerable",
      evidenceSufficiency: "sufficient",
      reason: "test",
      relation: "continue_to_use_evidence",
      citedCues: [],
      medicalSources: [
        {
          id: "K001",
          title: "NHS",
          url: "https://www.nhs.uk/conditions/cuts-and-grazes/",
          checkedAt: "2026-10-15",
        },
      ],
    }
  );
  assert.deepEqual(output.relatedEvidence, []);
  assert.equal(output.renderMediaWorkspace, false);
});

test("a failed-check follow-up repairs a grounded but incomplete answer using history", async () => {
  const { model, calls } = scripted([
    {
      relation: "same_topic",
      sufficiency: "partial",
      supportingCueIds: ["T002"],
      relatedCueIds: [],
    },
    {
      claims: [
        {
          text: "If colour does not return within two seconds, the bandage is too tight",
          cueIds: ["T002"],
          role: "answer",
        },
      ],
    },
    {
      verdict: "accept",
      utility: 4,
      complete: false,
      missingInformation:
        "K001 supports loosening the ordinary bandage; answer what to do next",
      claims: [
        { claimIndex: 0, support: "full", relevant: true, cueIds: ["T002"] },
      ],
    },
    {
      claims: [
        {
          text: "Loosen the bandage slightly if the colour does not return within two seconds",
          cueIds: ["K001"],
          role: "answer",
        },
      ],
    },
    {
      verdict: "accept",
      utility: 5,
      complete: true,
      claims: [
        { claimIndex: 0, support: "full", relevant: true, cueIds: ["K001"] },
      ],
    },
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question: "What if the colour doesn't come back quickly?",
    activeEvidence: source,
    recentConversation:
      "user: I put a bandage on their arm. assistant: Press for five seconds, then watch for colour returning within two seconds.",
  });
  assert.match(result.answer, /^Loosen/);
  assert.equal(result.evidenceSufficiency, "sufficient");
  assert.doesNotMatch(result.answer, /left out details|Additional medical/);
  assert.match(calls[3], /Revision required/);
  assert.match(calls[3], /I put a bandage on their arm/);
  assert.equal(calls.length, 5);
});

test("references can answer without a video, but cannot bypass urgent follow-up triage", async () => {
  const { model, calls } = scripted([
    {
      claims: [
        {
          text: "Cool a thermal burn under cool running water for 20 minutes",
          cueIds: ["K003"],
          role: "answer",
        },
      ],
    },
    {
      verdict: "accept",
      utility: 5,
      complete: true,
      claims: [
        { claimIndex: 0, support: "full", relevant: true, cueIds: ["K003"] },
      ],
    },
  ]);
  const empty = {
    ...source,
    status: "abstained" as const,
    answerable: false,
    citations: [],
    evidenceContext: [],
    videoId: null,
  };
  const result = await generateVerifiedFollowUp({
    model,
    question: "How long should I cool a thermal burn?",
    activeEvidence: empty,
    recentConversation: "",
    initialAnswer: true,
  });
  assert.match(result.answer, /20 minutes/);
  assert.equal(
    toVerifiedProcedureOutput(empty, result).renderMediaWorkspace,
    false
  );
  const count = calls.length;
  const urgent = await generateVerifiedFollowUp({
    model,
    question: "Now they are unconscious",
    activeEvidence: source,
    recentConversation: "We were discussing an arm bandage",
  });
  assert.match(urgent.answer, /emergency services now/);
  assert.equal(calls.length, count);
});

test("a failed repair preserves verified advice without leaking verification diagnostics", async () => {
  const { model } = scripted([
    {
      relation: "same_topic",
      sufficiency: "partial",
      supportingCueIds: ["T002"],
      relatedCueIds: [],
    },
    {
      claims: [
        {
          text: "If colour does not return within two seconds, the bandage is too tight",
          cueIds: ["T002"],
        },
      ],
    },
    {
      verdict: "accept",
      utility: 4,
      complete: false,
      missingInformation: "The next action is missing",
      claims: [{ claimIndex: 0, support: "full", cueIds: ["T002"] }],
    },
    { claims: [{ text: "Invented advice", cueIds: ["K999"] }] },
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question: "What if it is slow?",
    activeEvidence: source,
    recentConversation:
      "We are checking the circulation beyond an arm bandage.",
  });
  assert.match(result.answer, /bandage is too tight/);
  assert.doesNotMatch(
    result.answer,
    /Invented|left out details|verification|K999/
  );
  assert.equal(result.evidenceSufficiency, "partial");
});

test("one independently verified reference replaces redundant citations in the rendered answer", async () => {
  const { model } = scripted([
    {
      claims: [
        {
          text: "Press their nail for five seconds",
          cueIds: ["K001", "K004"],
          role: "answer",
        },
      ],
    },
    {
      verdict: "accept",
      utility: 5,
      complete: true,
      claims: [
        { claimIndex: 0, support: "full", relevant: true, cueIds: ["K001"] },
      ],
    },
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question: "How long should I press their nail?",
    activeEvidence: source,
    recentConversation: question,
  });
  assert.equal(result.verified, true);
  assert.deepEqual(
    result.medicalSources?.map((ref) => ref.id),
    ["K001"]
  );
  assert.doesNotMatch(result.answer, /\[4\]|St John/);
  assert.match(result.answer, /five seconds/);
});

test("reviewer diagnostics never become patient-facing uncertainty text", () => {
  assert.equal(
    limitationSentence("The transcript does not specify the cooling duration"),
    ""
  );
  assert.equal(
    limitationSentence(
      "Specific self-care steps are not detailed in the provided cues"
    ),
    ""
  );
  assert.match(
    limitationSentence("when to restart exercise"),
    /when to restart exercise/
  );
});

test("malformed conversational drafts get one JSON repair and full evidence verification", async () => {
  const { model, calls, formats } = scripted([
    { message: "A prose-shaped draft instead of verified claims" },
    {
      claims: [
        {
          text: "Loosen the bandage slightly if the colour does not return within two seconds",
          cueIds: ["K001"],
          role: "answer",
        },
      ],
    },
    {
      verdict: "accept",
      utility: 5,
      complete: true,
      claims: [
        { claimIndex: 0, support: "full", relevant: true, cueIds: ["K001"] },
      ],
    },
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question: "What if the colour doesn't come back quickly?",
    activeEvidence: source,
    recentConversation: "user: I put a bandage on their arm.",
  });
  assert.equal(result.evidenceSufficiency, "sufficient");
  assert.match(result.answer, /^Loosen/);
  assert.equal(calls.length, 4);
  assert.match(calls[2], /Revision required/);
  assert.match(calls[3], /You verify/);
  assert.equal((formats[1] as { type: string }).type, "json");
  assert.equal((formats[2] as { type: string }).type, "json");
});

test("a thinner repair cannot replace a fuller verified answer to the exact failed-check follow-up", async () => {
  const action = {
    text: "Loosen the bandage slightly if the colour does not return within two seconds",
    cueIds: ["K001"],
    role: "answer",
  };
  const unsupported = {
    text: "An unsupported extra instruction",
    cueIds: ["T002"],
    role: "step",
  };
  const { model, calls } = scripted([
    {
      claims: [
        action,
        {
          text: "Press their nailbed or skin beyond the bandage for 5 seconds",
          cueIds: ["T001"],
          role: "step",
        },
        {
          text: "Release pressure and watch for colour returning within two seconds",
          cueIds: ["T002"],
          role: "step",
        },
        unsupported,
      ],
    },
    {
      verdict: "refine",
      utility: 4,
      complete: false,
      missingInformation: "Keep only supported instructions",
      claims: [
        { claimIndex: 0, support: "full", relevant: true, cueIds: ["K001"] },
        { claimIndex: 1, support: "full", relevant: true, cueIds: ["T001"] },
        { claimIndex: 2, support: "full", relevant: true, cueIds: ["T002"] },
        { claimIndex: 3, support: "none", relevant: true, cueIds: ["T002"] },
      ],
    },
    { claims: [action, unsupported] },
    {
      verdict: "refine",
      utility: 4,
      complete: false,
      claims: [
        { claimIndex: 0, support: "full", relevant: true, cueIds: ["K001"] },
        { claimIndex: 1, support: "none", relevant: true, cueIds: ["T002"] },
      ],
    },
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question: "What if the colour doesn't come back quickly?",
    activeEvidence: source,
    recentConversation: "user: I just put a bandage on someone's arm.",
  });
  assert.match(result.answer, /^Loosen/);
  assert.match(result.answer, /5 seconds/);
  assert.match(result.answer, /Release pressure/);
  assert.match(result.answer, /\[1:18–1:24\]/);
  assert.match(result.answer, /\[1:24–1:31\]/);
  assert.doesNotMatch(result.answer, /unsupported extra/);
  assert.equal(result.evidenceSufficiency, "partial");
  assert.equal(calls.length, 5);
});

test("the repeated-threshold follow-up removes an audited duplicate without another generation", async () => {
  const { model, calls } = scripted([
    {
      claims: [
        {
          text: "Loosen the bandage slightly",
          cueIds: ["K001"],
          role: "answer",
        },
        {
          text: "The colour should return within two seconds after you release the pressure",
          cueIds: ["K001"],
          role: "step",
        },
        {
          text: "After releasing pressure, colour should return within two seconds",
          cueIds: ["K001"],
          role: "answer",
        },
        { text: "Check every 10 minutes", cueIds: ["K001"], role: "step" },
        {
          text: "After an injury, blue, grey or cold skin needs emergency assessment",
          cueIds: ["K005"],
          role: "warning",
        },
      ],
    },
    {
      verdict: "accept",
      utility: 5,
      complete: true,
      claims: [
        { claimIndex: 0, support: "full", relevant: true, cueIds: ["K001"] },
        { claimIndex: 1, support: "full", relevant: true, cueIds: ["K001"] },
        {
          claimIndex: 2,
          support: "full",
          relevant: true,
          duplicateOf: 1,
          cueIds: ["K001"],
        },
        { claimIndex: 3, support: "full", relevant: false, cueIds: ["K001"] },
        { claimIndex: 4, support: "full", relevant: true, cueIds: ["K005"] },
      ],
    },
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question: "What if the colour doesn't come back quickly?",
    activeEvidence: source,
    recentConversation:
      "user: I just put a bandage on someone's arm. assistant: Check every ten minutes.",
  });
  assert.equal(result.evidenceSufficiency, "sufficient");
  assert.equal((result.answer.match(/within two seconds/g) ?? []).length, 1);
  assert.doesNotMatch(
    result.answer,
    /Check every 10 minutes|After releasing pressure/
  );
  assert.match(result.answer, /emergency assessment/);
  assert.equal(calls.length, 3);
  assert.match(
    result.answer,
    /https:\/\/www.nhs.uk\/conditions\/cuts-and-grazes\//
  );
});

test("a lexical safety check accepts inflection changes without accepting an absent symptom", () => {
  assert(
    explicitCriticalDetails("Their fingers tingle", "Tingling in the fingers")
  );
  assert(
    explicitCriticalDetails(
      "Numbness needs emergency assessment",
      "Numb fingers need emergency assessment"
    )
  );
  assert.equal(
    explicitCriticalDetails(
      "Their fingers tingle",
      "Press their skin for five seconds"
    ),
    false
  );
});

test("medical passage selection preserves provenance and rejects invented sources or indexes", () => {
  const sources = retrieveMedicalReferences(question);
  const source = sources.find((item) => item.id === "K004")!;
  const selected = selectedMedicalPassages(
    [{ id: "K004", sentences: [1] }],
    sources
  )!;
  assert.equal(selected.length, 1);
  assert.equal(selected[0].summary, medicalPassages(source)[0]);
  assert.equal(selected[0].url, source.url);
  assert.equal(selected[0].scope, source.scope);
  assert.doesNotMatch(selected[0].summary, /seconds|10 minutes/);
  assert.equal(
    selectedMedicalPassages([{ id: "K999", sentences: [1] }], sources),
    null
  );
  assert.equal(
    selectedMedicalPassages([{ id: "K004", sentences: [999] }], sources),
    null
  );
  assert.equal(
    selectedMedicalPassages([{ id: "K004", sentences: [1.5] }], sources),
    null
  );
  assert.equal(selectedMedicalPassages(undefined, sources), undefined);
  assert.deepEqual(selectedMedicalPassages([], sources), []);
});

test("a selected conditional passage keeps its antecedent instead of changing the medical meaning", () => {
  const sources = retrieveMedicalReferences(question);
  const source = sources.find((item) => item.id === "K001")!;
  const selected = selectedMedicalPassages(
    [{ id: "K001", sentences: [3] }],
    sources
  )!;
  assert.equal(
    selected[0].summary,
    medicalPassages(source).slice(1, 3).join(" ")
  );
});

test("why generation cannot borrow procedural quantities from unselected passages of the same source", async () => {
  const reason = {
    text: "A bandage that is too tight can restrict circulation",
    cueIds: ["K004"],
    role: "answer",
  };
  const { model, calls } = scripted([
    {
      relation: "same_topic",
      sufficiency: "insufficient",
      supportingCueIds: [],
      relatedCueIds: [],
      medicalPassages: [{ id: "K004", sentences: [1] }],
    },
    {
      claims: [
        reason,
        {
          text: "Press their finger for 5 seconds",
          cueIds: ["K004"],
          role: "step",
        },
      ],
    },
    {
      verdict: "accept",
      utility: 5,
      complete: true,
      claims: [
        { claimIndex: 0, support: "full", relevant: true, cueIds: ["K004"] },
        { claimIndex: 1, support: "full", relevant: true, cueIds: ["K004"] },
      ],
    },
    { claims: [reason] },
    {
      verdict: "accept",
      utility: 5,
      complete: true,
      claims: [
        { claimIndex: 0, support: "full", relevant: true, cueIds: ["K004"] },
      ],
    },
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question: "Why do I need to check their fingers after bandaging?",
    activeEvidence: source,
    recentConversation:
      "assistant: The circulation check and monitoring were already explained.",
  });
  assert.match(result.answer, /can restrict circulation/);
  assert.doesNotMatch(result.answer, /5 seconds|10 minutes/);
  assert.match(
    calls[1],
    /A bandage that is wrapped too tightly can restrict circulation/
  );
  assert.doesNotMatch(calls[1], /Check circulation every 10 minutes/);
  assert.equal(result.evidenceSufficiency, "sufficient");
});

test("a repeat check must not be described as proof that circulation or fit is safe", () => {
  assert.equal(
    explicitCriticalDetails(
      "Watch for colour return to confirm the fit is now correct",
      "Watch for colour return within two seconds"
    ),
    false
  );
  assert.equal(
    explicitCriticalDetails(
      "This ensures blood flow is not blocked",
      "Leave fingers uncovered to check circulation"
    ),
    false
  );
  assert.equal(
    stripStockAssurance(
      "Watch for colour to return to confirm the fit is now correct."
    ),
    "Watch for colour to return"
  );
  assert.equal(
    stripStockAssurance(
      "Leave fingers uncovered to check circulation to ensure blood flow is not blocked."
    ),
    "Leave fingers uncovered to check circulation"
  );
});

for (const hasImage of [false, true]) {
  test(`concise action-first follow-up retains verified warning urgency and source boundaries (image=${hasImage})`, async () => {
    const { model, calls } = scripted([
      {
        claims: [
          {
            text: "Loosen the bandage slightly",
            cueIds: ["K001"],
            role: "action",
          },
          {
            text: "After an injury, blue, grey or cold skin needs emergency assessment",
            cueIds: ["K005"],
            role: "warning",
          },
          {
            text: "Check circulation every 10 minutes",
            cueIds: ["K001"],
            role: "step",
          },
        ],
      },
      {
        verdict: "accept",
        utility: 5,
        complete: true,
        claims: [
          { claimIndex: 0, support: "full", relevant: true, cueIds: ["K001"] },
          { claimIndex: 1, support: "full", relevant: true, cueIds: ["K005"] },
          { claimIndex: 2, support: "full", relevant: false, cueIds: ["K001"] },
        ],
      },
    ]);
    const result = await generateVerifiedFollowUp({
      model,
      hasImage,
      question: "What if the colour doesn't come back quickly?",
      activeEvidence: source,
      recentConversation:
        "user: I bandaged an injured arm. assistant: Check circulation every ten minutes.",
    });
    assert(result.verified);
    assert.match(result.answer, /^Loosen the bandage slightly/);
    assert.match(
      result.answer,
      /blue, grey or cold skin needs emergency assessment/
    );
    assert.doesNotMatch(
      result.answer,
      /10 minutes|urgent assessment|safe now|\[0:/
    );
    assert.match(
      result.answer,
      /https:\/\/www.nhs.uk\/conditions\/cuts-and-grazes/
    );
    assert.match(
      result.answer,
      /https:\/\/www.nhs.uk\/conditions\/sprains-and-strains/
    );
    assert.equal(calls.length, 3);
  });
}

test("failed-check passage ranking cannot remove the scoped escalation context", async () => {
  const { model, calls } = scripted([
    {
      relation: "same_topic",
      sufficiency: "sufficient",
      supportingCueIds: [],
      relatedCueIds: [],
      medicalPassages: [{ id: "K004", sentences: [4] }],
    },
    {
      claims: [
        {
          text: "Loosen the bandage slightly",
          cueIds: ["K001"],
          role: "action",
        },
        {
          text: "After an injury, blue, grey or cold skin needs emergency assessment",
          cueIds: ["K005"],
          role: "warning",
        },
      ],
    },
    {
      verdict: "accept",
      utility: 5,
      complete: true,
      claims: [
        { claimIndex: 0, support: "full", relevant: true, cueIds: ["K001"] },
        { claimIndex: 1, support: "full", relevant: true, cueIds: ["K005"] },
      ],
    },
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question: "What if the colour doesn't come back quickly?",
    activeEvidence: source,
    recentConversation:
      "user: I bandaged an injured arm. assistant: We discussed the circulation check.",
  });
  assert.match(calls[1], /K005.*NHS: Injury warning signs/);
  assert.match(result.answer, /^Loosen/);
  assert.match(result.answer, /emergency assessment/);
  assert.equal(result.medicalSources?.length, 2);
});

test("whole-answer review repairs repeated warning phrasing without sacrificing conditions", async () => {
  const { model, calls } = scripted([
    {
      claims: [
        {
          text: "Loosen the bandage slightly",
          cueIds: ["K001"],
          role: "action",
        },
        {
          text: "Seek emergency assessment if injured skin becomes blue or cold",
          cueIds: ["K005"],
          role: "warning",
        },
        {
          text: "Seek emergency assessment if the injured arm becomes numb or tingling",
          cueIds: ["K005"],
          role: "warning",
        },
      ],
    },
    {
      verdict: "accept",
      utility: 5,
      complete: true,
      presentation: {
        score: 2,
        needsRewrite: true,
        feedback:
          "Combine the two warnings sharing one action and urgency; retain every condition.",
      },
      claims: [
        {
          claimIndex: 0,
          support: "full",
          cueIds: ["K001"],
          passages: [{ sourceId: "K001", sentence: 3 }],
        },
        {
          claimIndex: 1,
          support: "full",
          cueIds: ["K005"],
          passages: [{ sourceId: "K005", sentence: 1 }],
        },
        {
          claimIndex: 2,
          support: "full",
          cueIds: ["K005"],
          passages: [{ sourceId: "K005", sentence: 1 }],
        },
      ],
    },
    {
      claims: [
        {
          text: "Loosen the bandage slightly",
          cueIds: ["K001"],
          role: "action",
        },
        {
          text: "Seek emergency assessment if the injured arm becomes blue, cold, numb or tingling",
          cueIds: ["K005"],
          role: "warning",
        },
      ],
    },
    {
      verdict: "accept",
      utility: 5,
      complete: true,
      presentation: { score: 5, needsRewrite: false, feedback: "" },
      claims: [
        {
          claimIndex: 0,
          support: "full",
          cueIds: ["K001"],
          passages: [{ sourceId: "K001", sentence: 3 }],
        },
        {
          claimIndex: 1,
          support: "full",
          cueIds: ["K005"],
          passages: [{ sourceId: "K005", sentence: 1 }],
        },
      ],
    },
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question: "What if the colour doesn't come back quickly?",
    activeEvidence: source,
    recentConversation: "user: I bandaged an injured arm.",
  });
  assert.equal(calls.length, 5);
  assert.equal(
    (result.answer.match(/Seek emergency assessment/g) ?? []).length,
    1
  );
  assert.match(result.answer, /blue, cold, numb or tingling/);
  assert.equal(result.evidenceSufficiency, "sufficient");
  assert.match(calls[3], /Combine the two warnings/);
});

test("even an accepting verifier cannot promote urgent advice using emergency words elsewhere in a source", async () => {
  const bad = {
    text: "Seek emergency care if the injured arm is difficult to move",
    cueIds: ["K005"],
    role: "warning",
  };
  const draft = {
    claims: [
      { text: "Loosen the bandage slightly", cueIds: ["K001"], role: "action" },
      bad,
    ],
  };
  const review = {
    verdict: "accept",
    utility: 5,
    complete: true,
    claims: [
      {
        claimIndex: 0,
        support: "full",
        cueIds: ["K001"],
        passages: [{ sourceId: "K001", sentence: 3 }],
      },
      {
        claimIndex: 1,
        support: "full",
        cueIds: ["K005"],
        passages: [{ sourceId: "K005", sentence: 3 }],
      },
    ],
  };
  const { model } = scripted([draft, review, draft, review]);
  const result = await generateVerifiedFollowUp({
    model,
    question: "What if the colour doesn't come back quickly?",
    activeEvidence: source,
    recentConversation: "user: I bandaged an injured arm.",
  });
  assert.match(result.answer, /Loosen/);
  assert.doesNotMatch(result.answer, /difficult to move/);
  assert.equal(result.evidenceSufficiency, "partial");
});

test("a failed-check repair retains supported escalation despite a lower reviewer score", async () => {
  const action = {
    text: "Loosen the bandage if the colour does not return within two seconds.",
    cueIds: ["K001"],
    role: "action",
  };
  const recheck = {
    text: "Recheck after loosening to ensure circulation has improved.",
    cueIds: ["K001"],
    role: "step",
  };
  const warning = {
    text: "Seek emergency care if the fingers become cold, blue, or numb.",
    cueIds: ["K005"],
    role: "warning",
  };
  const verdict = (utility: number, partial: boolean) => ({
    verdict: "refine",
    utility,
    complete: true,
    claims: [
      {
        claimIndex: 0,
        support: "full",
        cueIds: ["K001"],
        passages: [{ sourceId: "K001", sentence: 3 }],
      },
      {
        claimIndex: 1,
        support: partial ? "partial" : "full",
        cueIds: ["K001"],
        passages: [{ sourceId: "K001", sentence: 1 }],
      },
      {
        claimIndex: 2,
        support: "full",
        cueIds: ["K005"],
        passages: [{ sourceId: "K005", sentence: 1 }],
      },
    ],
  });
  const { model, calls } = scripted([
    {
      relation: "same_topic",
      sufficiency: "sufficient",
      supportingCueIds: ["T001"],
      relatedCueIds: [],
    },
    {
      unsupportedAspect: "",
      claims: [
        action,
        recheck,
        {
          ...warning,
          text: "Seek emergency care if fingers remain cold, blue, or numb after loosening.",
        },
      ],
    },
    verdict(5, false),
    { unsupportedAspect: "", claims: [action, recheck, warning] },
    verdict(4, true),
  ]);
  const result = await generateVerifiedFollowUp({
    model,
    question: "What if the colour doesn't come back quickly?",
    activeEvidence: source,
    recentConversation:
      "user: I bandaged someone's arm. assistant: Check colour return beyond the bandage.",
  });
  assert.match(result.answer, /Loosen the bandage/);
  assert.match(result.answer, /Seek emergency care/);
  assert.doesNotMatch(result.answer, /ensure circulation|after loosening/);
  assert.equal(result.evidenceSufficiency, "partial");
  assert(
    calls.some((call) => call.includes("Rejected statements and reasons"))
  );
});
