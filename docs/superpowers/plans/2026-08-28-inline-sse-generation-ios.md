# Inline SSE Generation — iOS Client Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the current iOS Chat and VideoCall flows consume the API Server stream as a terminal-aware, idempotent turn: drafts are provisional UI only, unexpected EOF is recovered with the same client message ID, and only server-committed text may drive voice.

**Architecture:** A Foundation-only incremental decoder and typed event layer sit below a pure value-state reducer. A feature-local async `ConversationTurnStream` service owns POST/GET recovery, finite retry, and one stable request identity; SwiftUI views retain only narrow local presentation state and apply reducer effects on the main actor. Chat commits bubbles only on output-ready. VideoCall paces provisional subtitle text but clears it at terminal and relies exclusively on the server-owned voice side channel.

**Tech Stack:** Swift 5 language mode with Xcode 26.5, iOS 26.5 deployment target, SwiftUI, Foundation `URLSession.AsyncBytes`, Swift concurrency, XCTest, file-system-synchronized Xcode groups.

**Spec:** `/Users/johnhuh619/projects/relationship-quest-chat/docs/superpowers/specs/2026-08-28-inline-sse-generation-design.md`

## Global Constraints

- Work in `/Users/johnhuh619/projects/frontend`; this plan document itself lives in the chat-svc documentation repository.
- iOS calls API Server only. Do not add a chat-svc, provider, PostgreSQL, streaming-gateway, or voice-service generation endpoint to the client.
- Preserve public POST and GET paths and request fields. `tts_client_id` remains optional and is sent to API Server.
- Create `client_message_id` exactly once when the user sends, then reuse it for initial POST, GET recovery, every automatic POST retry, and logging correlation.
- Remove the default UUID argument from low-level stream POST APIs so a retry cannot silently create a new logical turn.
- Store `X-Chat-Turn-Id` and last durable SSE ID for recovery. Do not derive public turn identity from job ID.
- SSE parsing must support LF, CRLF, arbitrary byte fragmentation, split UTF-8 scalars, multiline data, comments, a 256 KiB frame maximum, and signed-64-bit non-negative IDs.
- Unterminated final bytes are discarded. EOF is never success without current-attempt output-ready or failed.
- Accepted establishes one `generationJobId`, positive attempt, and mode. Current-attempt job/attempt mismatch invalidates provisional UI and enters recovery.
- Draft starts at `seq=0`; exact duplicates are ignored; a gap, reset-less draft-ID switch, or mismatched reset clears provisional UI.
- Draft text never enters committed message history, persistence, analytics text, TTS, `/speak`, clip text, or any other side effect.
- Output-ready atomically replaces provisional UI with committed segments. Failed clears provisional UI.
- Do not wait for audio/video at output-ready. Server-owned voice may start later and voice failure does not fail text.
- Only HTTP 404 or explicit `CHAT_STREAM_NOT_AVAILABLE` may fall back to legacy JSON. Active/assessment 409, generation 429, and edge 503 retry SSE with the same ID.
- Automatic transport retry is finite: initial POST plus at most three retries. Each unexpected EOF gets at most one two-second GET recovery before POST retry.
- Use `Retry-After` when valid; otherwise use 0.5, 1.0, then 2.0 seconds plus injected jitter from 0 through 0.25 seconds. Cap server delay at 10 seconds.
- Treat Swift task cancellation as normal view lifecycle cleanup and never show it as an error alert.
- Keep network/retry policy out of the two large views. Views own only local input, loading/error, provisional text, and committed message display.
- Add a minimal XCTest target before behavior changes. Do not rely on manual-only verification.
- Use TDD and task-owned commits. Run commands from `/Users/johnhuh619/projects/frontend`.

## State Ownership

| State | Owner | Lifetime |
|---|---|---|
| message text and stable client ID | immutable `ConversationTurnRequest` | one logical turn through terminal |
| public turn ID, accepted identity, durable cursor, draft sequence | `ConversationTurnState` value | one logical turn |
| POST/GET/retry timing | `ConversationTurnStream` service | one `run` task |
| Chat provisional bubble | `ChatRoomView @State` | until clear/commit |
| VideoCall provisional subtitle/pacer | `VideoCallView @State` | until clear/commit |
| committed messages and alerts | existing view state | screen lifetime |
| voice playback | existing server WebRTC/voice side channel | independent of POST SSE |

Do not introduce an app-global environment object. The stream service is feature-local and injected
into the runner; each view starts one task from its send action and cancellation follows that task.

## Dependency Graph and Parallel Waves

```text
Task 0: XCTest target
   |
   +----------------------+
   v                      v
Task 1: decoder       Task 2: transport/error
   |                      |
   +----------+-----------+
              v
      Task 3: state/retry service
              |
       +------+------+
       v             v
Task 4: Chat    Task 5: VideoCall
       |             |
       +------+------+
              v
       Task 6: integration/docs
```

Tasks 1 and 2 may run in separate worktrees after Task 0. Chat and VideoCall integration may run in
parallel only after the shared service is merged.

---

### Task 0: Add the Minimal `dokilabsTests` XCTest Target

**Lane:** Foundation, sequential.

**Files:**
- Modify: `IOS/dokilabs.xcodeproj/project.pbxproj`
- Create: `IOS/dokilabs.xcodeproj/xcshareddata/xcschemes/dokilabs.xcscheme`
- Create: `IOS/dokilabsTests/ConversationSSEDecoderTests.swift`

**Interfaces:**
- Consumes: existing `dokilabs` application target and file-system-synchronized project structure.
- Produces: one unit-test bundle with `@testable import dokilabs`, an app target dependency, and a test action reachable from scheme `dokilabs`.

- [ ] **Step 1: Record the current target baseline**

```bash
xcodebuild -project IOS/dokilabs.xcodeproj -list
```

Expected before edit: only target `dokilabs`, configurations Debug/Release, scheme `dokilabs`.

- [ ] **Step 2: Add a failing smoke test file**

Create:

```swift
import XCTest
@testable import dokilabs

final class ConversationSSEDecoderTests: XCTestCase {
    func testTestTargetLoadsApplicationModule() {
        XCTAssertFalse(String(describing: ConversationStreamAPI.self).isEmpty)
    }
}
```

This smoke test uses an existing application type, so target wiring can be committed green.

- [ ] **Step 3: Add the test product, target, synchronized group, and dependency**

In `project.pbxproj`, add a `dokilabsTests.xctest` product, `PBXNativeTarget` with Sources/Frameworks/
Resources phases, a `PBXFileSystemSynchronizedRootGroup` at `dokilabsTests`, a target dependency on
`dokilabs`, and Debug/Release configuration lists. Use:

```text
PRODUCT_BUNDLE_IDENTIFIER = com.dokilabs.dokilabsTests
GENERATE_INFOPLIST_FILE = YES
SWIFT_VERSION = 5.0
IPHONEOS_DEPLOYMENT_TARGET = 26.5
TEST_HOST = $(BUILT_PRODUCTS_DIR)/dokilabs.app/$(BUNDLE_EXECUTABLE_FOLDER_PATH)/dokilabs
BUNDLE_LOADER = $(TEST_HOST)
SWIFT_DEFAULT_ACTOR_ISOLATION = MainActor
```

Add the test target to the project target list and target attributes. Because both source roots are
file-system synchronized, do not add one PBX file reference/build-file entry per Swift source.
Create a shared `dokilabs` scheme whose build action contains the app and whose test action contains
`dokilabsTests`; keep launch/profile/archive actions pointed at the app.

- [ ] **Step 4: Confirm the target and passing smoke test**

```bash
xcodebuild -project IOS/dokilabs.xcodeproj -list
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro,OS=26.5' \
  -only-testing:dokilabsTests/ConversationSSEDecoderTests test
```

Expected: `dokilabsTests` appears and the smoke test passes.

- [ ] **Step 5: Commit target wiring**

```bash
git add IOS/dokilabs.xcodeproj/project.pbxproj \
  IOS/dokilabs.xcodeproj/xcshareddata/xcschemes/dokilabs.xcscheme \
  IOS/dokilabsTests
git commit -m "test: add iOS conversation stream test target"
```

---

### Task 1: Build a Foundation-Only Incremental SSE Decoder

**Lane:** Wave 1, parser owner.

**Files:**
- Create: `IOS/dokilabs/Services/ConversationSSEDecoder.swift`
- Modify: `IOS/dokilabsTests/ConversationSSEDecoderTests.swift`

**Interfaces:**
- Consumes: arbitrary `Data` chunks.
- Produces: `SSEFrame(event:id:data:)` only at a blank-line delimiter; no network or UI dependency.

- [ ] **Step 1: Write the parser matrix first**

Test byte-by-byte and mixed-size feeding for:

- LF `\n\n` and CRLF `\r\n\r\n` delimiters;
- Korean UTF-8 scalar split across every byte boundary;
- multiple frames in one chunk and delimiter split across chunks;
- multiline `data:` joined with `\n`;
- optional single space after colon and field lines without colon;
- comments/heartbeats and unknown fields;
- empty/non-negative/max `Int64` IDs;
- negative, non-decimal, overflow, and NUL-containing IDs as protocol errors;
- 262,144-byte accepted frame and 262,145-byte rejection including buffered delimiter policy;
- EOF with unterminated bytes discarded;
- invalid UTF-8 as protocol error, never replacement characters.

- [ ] **Step 2: Run tests and confirm parser symbols are missing**

```bash
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro,OS=26.5' \
  -only-testing:dokilabsTests/ConversationSSEDecoderTests test
```

- [ ] **Step 3: Implement the decoder as a value type**

Define:

```swift
struct SSEFrame: Equatable {
    let event: String?
    let id: Int64?
    let data: Data?
}

struct ConversationSSEDecoder {
    static let maximumFrameBytes = 262_144
    mutating func feed(_ chunk: Data) throws -> [SSEFrame]
    mutating func finish()
}
```

Buffer raw bytes until the earliest complete LF or CRLF delimiter, enforce the bound before growth,
then decode one completed frame as UTF-8. Parse ID from its ASCII bytes before integer conversion.
`finish()` clears unframed bytes and emits nothing. Opt this pure parser out of default main-actor
isolation using the Xcode 26-supported nonisolated declaration form so byte processing does not
become UI work.

- [ ] **Step 4: Verify and commit**

```bash
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro,OS=26.5' \
  -only-testing:dokilabsTests/ConversationSSEDecoderTests test
git add IOS/dokilabs/Services/ConversationSSEDecoder.swift \
  IOS/dokilabsTests/ConversationSSEDecoderTests.swift
git commit -m "feat: decode bounded iOS SSE frames"
```

---

### Task 2: Type the Public Events, Headers, GET Recovery, and HTTP Errors

**Lane:** Wave 1, transport owner.

**Files:**
- Modify: `IOS/dokilabs/Services/ConversationStreamAPI.swift`
- Create: `IOS/dokilabsTests/ConversationStreamAPITests.swift`

**Interfaces:**
- Consumes: Task 1 frames, API Server POST/GET, `X-Chat-Turn-Id`, `Retry-After`, and public error JSON.
- Produces: typed `ConversationStreamEnvelope`, `ConversationStreamEvent`, `ConversationStreamConnection`, and an injectable `ConversationStreamTransport`.

- [ ] **Step 1: Write typed payload-decoding tests**

Test exact accepted/draft/reset/sentence/output-ready/failed fields from the approved contract.
Require non-empty IDs/text, positive attempt, non-negative sequence, segments with `segmentId/text`,
durable IDs on durable events, and no durable ID on draft. Unknown events and comment frames are
ignored safely; malformed known events throw protocol error.

- [ ] **Step 2: Write transport tests with a custom `URLProtocol`**

Assert POST sends one caller-provided `client_message_id`, optional `tts_client_id`, auth, JSON, and
SSE accept header. Assert GET path is
`/api/v1/conversations/{characterRef}/turns/{turnID}/events` with `Last-Event-ID` when available.
Assert response captures `X-Chat-Turn-Id` case-insensitively.

For non-200, read at most 16 KiB and decode:

```json
{"detail":{"code":"ASSESSMENT_BACKLOG","retryable":true}}
```

Test integer-seconds and HTTP-date `Retry-After`, bounded to 10 seconds. Oversized/malformed error
body yields a safe server error without exposing body text.

- [ ] **Step 3: Run focused tests**

```bash
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro,OS=26.5' \
  -only-testing:dokilabsTests/ConversationStreamAPITests test
```

- [ ] **Step 4: Define exact public event values**

Use immutable `Decodable/Equatable` payload structs and:

```swift
struct ConversationStreamEnvelope: Equatable {
    let id: Int64?
    let event: ConversationStreamEvent
}

enum ConversationStreamEvent: Equatable {
    case accepted(Accepted)
    case draftDelta(DraftDelta)
    case draftReset(DraftReset)
    case sentence(Sentence)
    case outputReady(OutputReady)
    case failed(StreamFailure)
    case ignored
}

struct ConversationStreamConnection {
    let turnID: String?
    let events: AsyncThrowingStream<ConversationStreamEnvelope, Error>
}
```

The decoder validates all known-event schema before yielding. Audio/video may decode as `.ignored`
because this text-turn runner completes at output-ready and media remains on existing channels.

- [ ] **Step 5: Replace static UUID generation with an injected transport**

Define `ConversationTurnRequest` here with character reference, message, required client message ID,
and optional TTS client ID. No initializer argument has a UUID default.

Define:

```swift
protocol ConversationStreamTransport {
    func post(_ request: ConversationTurnRequest) async throws -> ConversationStreamConnection
    func events(
        characterRef: String,
        turnID: String,
        afterEventID: Int64?
    ) async throws -> ConversationStreamConnection
}
```

The live implementation owns an injected `URLSession`; views use `.live`. There is no default value
for `clientMessageID`. Wrap `AsyncBytes` immediately in an `AsyncThrowingStream`, feed Task 1 decoder,
and cancel the URLSession-reading task from `onTermination`.

Delete the old LF-only `Data.firstRange(of: Data([0x0A, 0x0A]))` parser and its private line/JSON
helpers in this task; `ConversationStreamAPI` has exactly one SSE decoding path afterward.

- [ ] **Step 6: Define fallback and retry predicates by code**

`StreamError.shouldFallBack` is true only for HTTP 404 or code
`CHAT_STREAM_NOT_AVAILABLE`. It is false for generic 409. Add `shouldRetryStream` for retryable failed,
`GENERATION_IN_PROGRESS`, `ASSESSMENT_BACKLOG`, `GENERATION_CAPACITY_EXCEEDED`,
`CHAT_STREAM_CAPACITY_EXCEEDED`, and retryable 5xx transport failures.

- [ ] **Step 7: Verify and commit**

```bash
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro,OS=26.5' \
  -only-testing:dokilabsTests/ConversationStreamAPITests test
git add IOS/dokilabs/Services/ConversationStreamAPI.swift \
  IOS/dokilabsTests/ConversationStreamAPITests.swift
git commit -m "feat: type iOS conversation stream transport"
```

---

### Task 3: Implement the Pure Turn Reducer and Finite Recovery Runner

**Lane:** Wave 2, state-machine owner.

**Files:**
- Create: `IOS/dokilabs/Services/ConversationTurnStream.swift`
- Create: `IOS/dokilabsTests/ConversationTurnStateTests.swift`
- Create: `IOS/dokilabsTests/ConversationTurnStreamTests.swift`

**Interfaces:**
- Consumes: Task 2 transport/envelopes.
- Produces: `ConversationTurnRequest`, `ConversationTurnState.reduce`, UI-only `ConversationTurnEffect`, and `ConversationTurnStream.run` with GET recovery and same-ID retry.

- [ ] **Step 1: Write the reducer transition matrix**

Test:

- accepted binds job/attempt/mode and advances cursor;
- replayed accepted with the same identity is idempotent; accepted at exactly the prepared next
  attempt advances the fence;
- first draft requires seq 0, next exact seq appends, duplicate seq ignores;
- gap, reset-less draft-ID change, attempt mismatch, or wrong reset clears draft and returns protocol
  recovery;
- matching reset clears only the current draft;
- sentence advances durable cursor but creates no committed UI effect;
- output-ready clears draft, emits committed segments once, and becomes success terminal;
- failed clears draft and becomes failed terminal with retryability;
- duplicate/older durable ID ignores; current job mismatch is protocol failure;
- no transition emits a voice, TTS, `/speak`, media, persistence, or analytics-text effect.

Use this finite effect surface:

```swift
enum ConversationTurnEffect: Equatable {
    case accepted(jobID: String, attempt: Int, executionMode: String)
    case appendDraft(delta: String, complete: String)
    case clearDraft
    case commit(segments: [String])
}
```

- [ ] **Step 2: Write runner tests with an injected fake transport/clock/jitter**

Cover:

1. normal POST terminal;
2. draft then EOF clears before any recovery call;
3. EOF + turn ID performs one GET from last durable ID and accepts output-ready;
4. GET no terminal performs POST with the exact original request/client ID;
5. retryable failed and busy HTTP use Retry-After or 0.5/1/2 + injected jitter;
6. initial plus three POST attempts maximum;
7. non-retryable failed does not retry;
8. 404/explicit unavailable throws fallback without retry;
9. generic 409 never falls back;
10. cancellation stops sleep/network and returns without user-facing error;
11. output-ready received before transport EOF ends successfully;
12. protocol violation clears provisional state, then uses GET/POST recovery rather than committing
    draft.

- [ ] **Step 3: Run focused tests and confirm missing service**

```bash
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro,OS=26.5' \
  -only-testing:dokilabsTests/ConversationTurnStateTests \
  -only-testing:dokilabsTests/ConversationTurnStreamTests test
```

- [ ] **Step 4: Preserve one immutable request identity**

Consume Task 2 `ConversationTurnRequest`. The view creates it once; the runner never copies it with
a different ID. When a retryable failed attempt ends, prepare the reducer for exactly the next
accepted attempt without clearing the client message ID or public turn ID.

- [ ] **Step 5: Implement the value reducer**

Keep phase, job, attempt, mode, durable cursor, draft ID/next sequence/text, and terminal in one struct.
`reduce` is synchronous and side-effect-free. On protocol fault it first produces `clearDraft`, marks
the draft unusable, and asks the runner to recover terminal state.

- [ ] **Step 6: Implement finite async orchestration outside views**

`run(request:onEffect:)` opens POST, stores returned turn ID, consumes events until terminal, and
delivers effects on `@MainActor`. Unexpected EOF/transport/protocol error invokes `clearDraft`, then
one two-second GET when turn ID exists. If no terminal, sleep by injected policy and reuse the same
request for POST. Throw a stable exhausted error after the fourth POST open.

Do not use detached tasks. Cancellation of the view-owned task cancels stream consumption, recovery,
and sleep through structured concurrency.

- [ ] **Step 7: Verify and commit**

```bash
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro,OS=26.5' \
  -only-testing:dokilabsTests/ConversationTurnStateTests \
  -only-testing:dokilabsTests/ConversationTurnStreamTests test
git add IOS/dokilabs/Services/ConversationTurnStream.swift \
  IOS/dokilabsTests/ConversationTurnStateTests.swift \
  IOS/dokilabsTests/ConversationTurnStreamTests.swift
git commit -m "feat: recover iOS conversation turns by stable identity"
```

---

### Task 4: Integrate Committed-Only Semantics into `ChatRoomView`

**Lane:** Wave 3, Chat owner.

**Files:**
- Modify: `IOS/dokilabs/Views/ChatViews.swift`
- Create: `IOS/dokilabsTests/ChatConversationTurnTests.swift`

**Interfaces:**
- Consumes: Task 3 runner/effects and existing legacy `ConversationAPI.send`.
- Produces: one provisional draft bubble and output-ready-only committed bubbles; legacy fallback only for explicit unsupported.

- [ ] **Step 1: Write view-adapter behavior tests around a pure effect helper**

Extract a small value helper from the view that maps stream effects to draft and committed strings.
Test draft remains outside `[ChatMessage]`, reset/EOF clears it, output-ready appends committed segments
once, duplicate commit does nothing, and no sentence event appends a bubble.

- [ ] **Step 2: Run focused tests**

```bash
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro,OS=26.5' \
  -only-testing:dokilabsTests/ChatConversationTurnTests test
```

- [ ] **Step 3: Create the request once in `send()`**

After appending the user's bubble, construct one UUID string and one `ConversationTurnRequest`.
Pass that same value to `ConversationTurnStream.run`. Keep `isSending` true through recovery/retry so
the same screen cannot start a later turn before terminal.

- [ ] **Step 4: Replace manual event parsing with effects**

Remove `hasStreamedReply`, `pending`, draft-derived committed bubbles, `shownCount`, `takeSentence`,
`lastTexts`, and `removeLastMessages`. Apply:

```text
appendDraft -> draft = complete
clearDraft  -> draft = nil
commit      -> draft = nil; append each non-empty committed segment
```

On runner cancellation, return silently. On exhausted/non-retryable failure, clear draft and show the
existing error alert. On fallback error only, call legacy JSON once with the same message.

- [ ] **Step 5: Verify and commit**

```bash
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro,OS=26.5' \
  -only-testing:dokilabsTests/ChatConversationTurnTests test
git add IOS/dokilabs/Views/ChatViews.swift \
  IOS/dokilabsTests/ChatConversationTurnTests.swift
git commit -m "feat: commit chat bubbles only at stream terminal"
```

---

### Task 5: Make VideoCall Draft Visual-Only and Server Voice-Only

**Lane:** Wave 3, VideoCall owner.

**Files:**
- Modify: `IOS/dokilabs/Views/VideoCallView.swift`
- Modify: `IOS/dokilabs/Services/StreamTextPacer.swift`
- Create: `IOS/dokilabsTests/VideoCallConversationTurnTests.swift`

**Interfaces:**
- Consumes: Task 3 effects, existing subtitle pacer, `RtcVoiceSession`/`SpeechActivity`, and legacy playback.
- Produces: provisional paced subtitle outside committed messages and no client-originated speech for streamed or legacy server-owned voice turns.

- [ ] **Step 1: Write effect-adapter tests**

Test first draft starts one provisional subtitle, later deltas feed the same pacer, clear/reset cancels
pacer and removes provisional text, output-ready cancels provisional pacing and commits exactly one
whole reply, and failed/EOF commits none. Assert the adapter protocol has no voice/speak effect.

- [ ] **Step 2: Run focused tests**

```bash
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro,OS=26.5' \
  -only-testing:dokilabsTests/VideoCallConversationTurnTests test
```

- [ ] **Step 3: Separate provisional subtitle from committed `messages`**

Add one `@State` provisional string and let the subtitle display prefer it while active. The pacer
updates only that string; it never calls `replaceLastReply`. On output-ready, reset the pacer, clear
provisional text immediately, join committed segments, append one call message, finish turn budget,
and start follow-up clip selection from committed text.

- [ ] **Step 4: Remove every client speech dispatch from the turn path**

Delete `pending`, `spoken`, `speakCompletedSentences`, `speechChain`, and all calls to
`streamSpeech`. Remove the `/speak` helper entirely when no non-conversation caller remains. Continue
sending `tts_client_id` in initial stream and legacy JSON requests; the server dispatches committed
segments after commit. Set local dispatch-complete bookkeeping at output-ready so video state does not
wait for a removed HTTP call; actual mouth activity continues to follow the existing incoming audio
measurement.

When no live voice channel exists, keep existing server-returned MP3 playback in the legacy response.
When a live channel exists, do not replay the same text from iOS.

- [ ] **Step 5: Add a source-level duplicate-voice gate**

Run and require no match:

```bash
! rg -n 'appending\(path: "/speak"\)|speakCompletedSentences|streamSpeech\(' \
  IOS/dokilabs/Views/VideoCallView.swift
```

This complements reducer tests and prevents the present draft-to-voice path from returning.

- [ ] **Step 6: Verify and commit**

```bash
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro,OS=26.5' \
  -only-testing:dokilabsTests/VideoCallConversationTurnTests test
git add IOS/dokilabs/Views/VideoCallView.swift \
  IOS/dokilabs/Services/StreamTextPacer.swift \
  IOS/dokilabsTests/VideoCallConversationTurnTests.swift
git commit -m "fix: keep streamed draft out of iOS voice"
```

---

### Task 6: Run Full iOS Verification and Document the Contract

**Lane:** Final integration, after Tasks 4 and 5.

**Files:**
- Create: `IOS/CONVERSATION_STREAMING.md`
- Create: `IOS/dokilabsTests/ConversationStreamIntegrationTests.swift`
- Modify: `IOS/dokilabs/Services/ConversationStreamAPI.swift`
- Modify: `IOS/dokilabs/Services/ConversationTurnStream.swift`

**Interfaces:**
- Consumes: all previous iOS tasks and both worker/inline public contracts.
- Produces: one buildable/tested app and a concise maintenance contract for future iOS work.

- [ ] **Step 1: Add one end-to-end fake transport test**

Through the real decoder, typed transport, reducer, and runner, fragment accepted/draft/output-ready
bytes across UTF-8 and delimiter boundaries. Assert one stable ID, one public turn ID, provisional
effects, one committed effect, no voice effect, and successful terminal. Add EOF→GET and
retryable-failed→same-ID POST variants.

- [ ] **Step 2: Run the entire XCTest target**

```bash
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro,OS=26.5' test
```

- [ ] **Step 3: Build the application without signing**

```bash
xcodebuild -project IOS/dokilabs.xcodeproj -scheme dokilabs \
  -sdk iphonesimulator -configuration Debug CODE_SIGNING_ALLOWED=NO build
```

- [ ] **Step 4: Run static contract searches**

```bash
! rg -n 'clientMessageID: String = UUID\(\)' IOS/dokilabs
! rg -n 'status == 409|case 409: throw StreamError.notAvailable' \
  IOS/dokilabs/Services/ConversationStreamAPI.swift
! rg -n 'appending\(path: "/speak"\)' IOS/dokilabs/Views/VideoCallView.swift
rg -n 'X-Chat-Turn-Id|Last-Event-ID|262_144|CHAT_STREAM_NOT_AVAILABLE' \
  IOS/dokilabs/Services
```

- [ ] **Step 5: Document maintenance invariants**

In `IOS/CONVERSATION_STREAMING.md`, document API-Server-only topology, stable request ID, parser
bounds, accepted identity, draft sequencing, terminal semantics, finite GET/POST retry, exact fallback
rule, and server-only voice. State that output-ready does not imply media/assessment completion and
that no concurrency capacity is inferred from iOS tests.

- [ ] **Step 6: Commit final integration**

```bash
git add IOS/CONVERSATION_STREAMING.md IOS/dokilabs/Services/ConversationStreamAPI.swift \
  IOS/dokilabs/Services/ConversationTurnStream.swift \
  IOS/dokilabsTests/ConversationStreamIntegrationTests.swift
git commit -m "docs: define iOS conversation stream lifecycle"
```

---

## Final Verification

- [ ] The `dokilabsTests` target is listed and runs from scheme `dokilabs`.
- [ ] Decoder handles LF/CRLF, UTF-8 fragmentation, multiline data, IDs, and 256 KiB bound.
- [ ] Low-level POST requires an explicit stable client message ID.
- [ ] Accepted binds job/attempt/mode; draft sequencing detects duplicate/gap/reset errors.
- [ ] EOF without terminal clears draft before GET/POST recovery.
- [ ] GET and every POST retry retain the same client message ID and public turn ID when available.
- [ ] Only 404/explicit not-available uses legacy JSON; busy statuses stay on SSE retry.
- [ ] Chat stores no draft-derived committed bubble.
- [ ] VideoCall stores provisional subtitle outside messages and contains no `/speak` path.
- [ ] Output-ready commits text immediately without waiting for audio/video.
- [ ] Cancellation is silent and structured; exhausted retry is a user-visible error.
- [ ] Full XCTest target and unsigned simulator build pass.
