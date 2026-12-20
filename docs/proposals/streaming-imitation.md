# Proposal: Streaming Imitation — show it, let the model understand it live

**Status:** idea / discussion. No code changes yet.

## One-liner

Today Imitate is *record → then ask*: the user demonstrates, and after they stop, the model gets **one** keyframe with numbered dots plus a list of raw coordinates (`build_imitation_prompt`). We propose *imitate while streaming*: every demonstrated step is streamed to the model **as it happens**, with what the user actually touched, so the model builds an understanding of the intent online. By the time the user pauses, the model already knows what they are doing and can offer to finish the rest.

> Show, don't tell: the demonstration *is* the prompt.

## Why the current pipeline caps out

- **Coordinates, not semantics.** `DemoStep` stores `click at (412, 388)`. The model never sees *what* was clicked, only a dot on the final frame. Once the list scrolls, a dialog opens, or the next row sits elsewhere, the trace stops generalizing.
- **One frame for the whole demo.** Intermediate states (a menu that opened, a value that changed) are lost, and these are exactly what reveal intent ("copy cell → switch window → paste").
- **Pattern detection is geometric.** `ProactivePatternDetector._signature` buckets X into 80-unit columns and looks for an exactly repeated cycle. Changing columns, moving windows, or inserting one stray action breaks it.

## Proposed loop

```
human acts ──► step event + evidence ──stream──► model keeps an intent hypothesis
     ▲                                                  │ (confident & ≥2 consistent iterations)
     │                                                  ▼
 corrections ◄── Collab-style execution ◄── "Want me to do the remaining N?"
```

1. **Capture evidence per step.** For each click/type/drag: a crop around the pointer *before* the action, plus the full frame *after* the UI settles. The recorder and `ScreenStreamer` already provide everything needed for this.
2. **Stream to the model.** Push each step as an interleaved `text event + images` message:
   - Gemini Live / OpenAI Realtime already stream screen frames, so add the step events to that same session.
   - `openai_compat` uses a sliding window of the last N steps.
3. **Ground semantics immediately.** The model describes every step as *what* rather than *where*, e.g. `click "Approve" button in row 3 of the invoice table`. This single change is what lets the demonstration generalize.
4. **Maintain an intent program.** The model emits a small structured line that the existing `ActionStreamParser` can carry, for example:
   `INTENT: {"for_each": "unprocessed invoice row", "do": ["click Approve", "type note 'ok'", "press Enter"], "until": "no rows left", "confidence": 0.8}`
5. **Proactive offer.** When confidence is high and at least 2 iterations agree, show *"I see you're approving each invoice — finish the remaining 37?"*. The cheap geometric detector can stay as a trigger, with the model as verifier.
6. **Execute with Collab safety.** Do one item, let the human glance at it, then batch. Every step is grounded by its semantic target, not by a replayed coordinate.
7. **Corrections are demonstrations too.** If the human grabs the mouse mid-run (the existing yield/epoch machinery), whatever they do next is streamed back as a correction and updates the intent. This ties Imitate and full-duplex interruption into a single loop.

## Why this is interesting beyond the repo

This is essentially classic programming-by-demonstration, e.g. Cypher's *Eager* (1991), which spotted repetitive actions and offered to finish them. That line of work stalled because it needed access to app internals in order to generalize. A VLM watching pixels removes that requirement, and streaming makes the takeover offer arrive at the moment the user would actually want it.

## How we'd know it works

A small suite of repetitive cross-app tasks (table rows, file renames, form filling, copy between two windows) measuring:

- **demos-to-understand:** how many iterations it takes before the inferred intent is correct
- **completion rate** on the remaining items
- **human corrections** needed during execution
- **time vs. a verbal-prompt baseline**, where the user describes the same task in words instead of demonstrating it

Ablations: coordinates-only (current) vs. semantic grounding; one keyframe vs. streamed evidence.

## Suggested first step

Keep the current API but enrich `DemoStep` with `target_desc` (filled from the pre-action crop) and `after_jpeg`. Then switch `build_imitation_prompt` to an interleaved, per-step message list. That alone should test the core hypothesis before any live-streaming work.
