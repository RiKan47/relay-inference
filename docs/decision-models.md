# Evaluating a typed decision layer

Research snapshot: 2026-10-08. This is a planned experiment, not an implemented model or a measured improvement.

Recent typed decision models take context plus bounded questions and return choices, scores or yes/no probabilities. [Cloudflare released Clef and Clef-flash on October 1](https://blog.cloudflare.com/clef-decision-models/). [Liquid AI released open-weight d1-3B and the experimental d1-omni-600M on October 7](https://www.liquid.ai/blog/d1-open). These are candidates for triage and extraction checks; provider benchmark results do not establish performance on this application's invoices.

## Jev and Clef comparison

[Jev's official API](https://docs.typesafe.ai/api) accepts one state and named `choice`, `score` or `noul` questions. It is a hosted candidate for establishing the comparison baseline. Use a resolved/versioned model identity in experiment artifacts, rather than attributing stable behavior to a moving alias.

[Clef-flash](https://huggingface.co/Cloudflare/clef-flash) is an Apache-2.0, 9B multimodal checkpoint; [Clef](https://huggingface.co/Cloudflare/clef) is the larger 27B alternative. Cloudflare offers a [Workers AI decision endpoint](https://developers.cloudflare.com/workers-ai/models/clef-flash/) for typed questions, with text/structured state and optional embedded images. Its availability as weights also makes an eventual local experiment possible. Quantization, context length and runtime memory must be tested before committing to a laptop deployment.

For this product, first compare **Jev versus Clef-flash on identical invoice evidence-support and review-routing cases**. Add larger Clef if the difficult-case quality justifies its resource cost. This is a proposed comparison, not a conclusion that one model is better. Vendor probabilities need held-out calibration checks on our domain. TypeSafe's marketing language about hallucinations should not be read as a guarantee that an invoice decision is correct.

No hosted calls have been made and no provider credentials have been configured for this project. Provider outages, invalid output and latency must leave the existing review workflow usable; a future shadow worker should not hold document approval hostage to an unavailable external model.

## Role in Relay

Extraction proposes a record and evidence. Ordinary code validates required fields, dates and money. A decision worker could independently score whether a proposed field is supported by the document and choose a review queue. The application should record its probabilities, question/policy version, pinned checkpoint, execution attempt and latency. It should initially run in shadow mode: log the recommendation while keeping human approval and existing routing unchanged.

A bounded decision model does not itself write arbitrary invoice fields. Freeform extraction or OCR still needs its own parser/model. Arithmetic, tenant authorization, idempotency and final review permissions belong to application code.

## Candidate and resource check

[d1-omni-600M](https://huggingface.co/LiquidAI/d1-omni-600M) is small enough to investigate for CPU prototyping, but it is an experimental checkpoint. Its card requires Transformers >=5.15 and custom model code; review and pin that code before execution in a separate worker environment. Do not upgrade the existing MiniLM environment in place. [d1-3B](https://huggingface.co/LiquidAI/d1-3B) is another candidate when the laptop worker is configured. Neither has been downloaded, run or benchmarked here. GPU feasibility depends on actual memory, quantization, runtime and driver support.

## Acceptance experiment

1. Assemble labeled held-out invoice cases: correct fields, plausible wrong fields, missing/ambiguous evidence, unfamiliar layouts and instruction-like document text. Keep development cases separate.
2. Compare rules alone, the decision model, and a simple calibrated classifier when sufficient labeled features exist.
3. Measure per-field support accuracy, false acceptance of wrong fields, review-routing errors, abstention coverage, Brier score/calibration and end-to-end latency. Report dataset size and subgroup failures.
4. Replay recorded inputs under a new pinned model/question version before promotion. Test worker loss and invalid output alongside model quality.
5. Choose a routing threshold from measured tradeoffs. A high reported probability is not proof of correctness or permission to approve a record.

This experiment adds a concrete model lifecycle and rollout decision to the existing distributed-job ownership work. It should earn its place through evaluation rather than its release date.
