# 小慈 memory redesign — research and design

**Status:** proposal for user review; no implementation or tests run. Read from the current working tree, including its uncommitted changes, on 2026-11-18. This document is the only file created for this task.

## 1. Diagnosis

1. **A relevant note is present but does not answer the question.** `memory.current_facts()` chooses the latest row for `(kind, subject)` in `app/services/memory.py:372-386`; `render_block()` emits a small category summary in `:325-357`. For the test chat the note was supplied in the startup block (`app/services/live_session.py:1123-1135`), but it was phrased from the patient's perspective and not directly connected to the question about the daughter. The preamble says never to raise another person's private matters (`memory.py:296-304`), so a cautious model can comfort without using it. Date/source context is sparse, and the block is static for the whole live session.

2. **Recall is weakly ranked and the voice instructions under-specify when to use it.** GPT-Live gets its memory block once at session start (`live_session.py:1123-1135`). A backend `get_patient_memory(query)` already exists (`tool_registry.py:974-985`; schema and instruction at `gpt_live_config.py:186,394`), but it scans the current facts with substring/word matching, returns up to 10 unranked rows, and the prompt says to use it only when prior context “materially improves” the interaction. This misses a clear question-to-entity match, and increases the chance of a tool round trip. Text chat currently injects the whole rendered block per reply (`conversation.py:750-768`) instead of doing query-targeted recall.

3. **The extractor/validator lets a direct question replace a fact.** The extraction prompt says not to save questions (`memory.py:461-468`), but code is the final guard: `lasting()` checks `_NOT_LASTING` (`memory.py:59-72,144-167`), whose question phrases include reported forms such as `詢問`, `請問`, `想知道`, and `問`, but omit direct forms such as `會不會`, `是不是`, `有沒有`, `要不要`, `嗎`, and `呢`. `store_facts()` then inserts another row for that `(conversation_id, kind, subject)` and `CURRENT_FACTS_SQL` makes the newest row win (`memory.py:372-375,400-434`). Thus `女兒會不會回來` validates and replaces `女兒週末不會回來看我` as the visible fact.

## 2. Data model and idempotent migration

Keep `patient_memory` as the auditable assertion/version table; don't turn it into an opaque vector store. A chat assertion has a capture date, and superseded assertions remain available in the patient's dated graph/history until the patient deletes them. “First/last said” below means first/last **chat date that captured this same assertion**, not a word-aligned timestamp. Exact utterance timestamps would require supplying timestamp metadata to extraction and are a privacy decision (see §8).

Add this to `sql/init.sql` after `patient_memory` and before dependent indexes/tables. `init.sql` runs on every startup, so every DDL operation is repeat-safe. Existing `created_at` is the fallback date for legacy records.

```sql
ALTER TABLE patient_memory ADD COLUMN IF NOT EXISTS first_said_at TIMESTAMPTZ;
ALTER TABLE patient_memory ADD COLUMN IF NOT EXISTS last_said_at TIMESTAMPTZ;
ALTER TABLE patient_memory ADD COLUMN IF NOT EXISTS mention_count INTEGER;
ALTER TABLE patient_memory ADD COLUMN IF NOT EXISTS superseded_at TIMESTAMPTZ;
ALTER TABLE patient_memory ADD COLUMN IF NOT EXISTS superseded_by UUID;
ALTER TABLE patient_memory ADD COLUMN IF NOT EXISTS contradiction_of UUID;

UPDATE patient_memory
SET first_said_at = COALESCE(first_said_at, created_at),
    last_said_at = COALESCE(last_said_at, created_at),
    mention_count = COALESCE(NULLIF(mention_count, 0), 1)
WHERE first_said_at IS NULL OR last_said_at IS NULL OR mention_count IS NULL OR mention_count < 1;

ALTER TABLE patient_memory ALTER COLUMN first_said_at SET DEFAULT NOW();
ALTER TABLE patient_memory ALTER COLUMN last_said_at SET DEFAULT NOW();
ALTER TABLE patient_memory ALTER COLUMN mention_count SET DEFAULT 1;
ALTER TABLE patient_memory ALTER COLUMN first_said_at SET NOT NULL;
ALTER TABLE patient_memory ALTER COLUMN last_said_at SET NOT NULL;
ALTER TABLE patient_memory ALTER COLUMN mention_count SET NOT NULL;

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_patient_memory_mention_count'
                 AND conrelid = 'patient_memory'::regclass) THEN
    ALTER TABLE patient_memory ADD CONSTRAINT ck_patient_memory_mention_count CHECK (mention_count > 0);
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_patient_memory_superseded_by'
                 AND conrelid = 'patient_memory'::regclass) THEN
    ALTER TABLE patient_memory ADD CONSTRAINT fk_patient_memory_superseded_by
      FOREIGN KEY (superseded_by) REFERENCES patient_memory(memory_id) ON DELETE SET NULL;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fk_patient_memory_contradiction_of'
                 AND conrelid = 'patient_memory'::regclass) THEN
    ALTER TABLE patient_memory ADD CONSTRAINT fk_patient_memory_contradiction_of
      FOREIGN KEY (contradiction_of) REFERENCES patient_memory(memory_id) ON DELETE SET NULL;
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_patient_memory_active_recall
  ON patient_memory(u_id, kind, subject, last_said_at DESC)
  WHERE superseded_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_patient_memory_u_id_id
  ON patient_memory(u_id, memory_id);

CREATE TABLE IF NOT EXISTS patient_memory_entity (
  entity_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  u_id INTEGER NOT NULL REFERENCES "user"(u_id) ON DELETE CASCADE,
  memory_id UUID NOT NULL,
  entity_type VARCHAR(12) NOT NULL CHECK (entity_type IN ('person','topic','place','pet')),
  label VARCHAR(80) NOT NULL,
  normalized_name VARCHAR(80) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  UNIQUE (u_id, entity_id),
  UNIQUE (u_id, memory_id, normalized_name),
  FOREIGN KEY (u_id, memory_id) REFERENCES patient_memory(u_id, memory_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_patient_memory_entity_lookup
  ON patient_memory_entity(u_id, normalized_name);

CREATE TABLE IF NOT EXISTS patient_memory_link (
  u_id INTEGER NOT NULL REFERENCES "user"(u_id) ON DELETE CASCADE,
  from_entity_id UUID NOT NULL,
  to_entity_id UUID NOT NULL,
  relation VARCHAR(24) NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
  PRIMARY KEY (u_id, from_entity_id, to_entity_id, relation),
  CHECK (from_entity_id <> to_entity_id),
  FOREIGN KEY (u_id, from_entity_id) REFERENCES patient_memory_entity(u_id, entity_id) ON DELETE CASCADE,
  FOREIGN KEY (u_id, to_entity_id) REFERENCES patient_memory_entity(u_id, entity_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_patient_memory_link_to ON patient_memory_link(u_id, to_entity_id);
```

**Existing-row migration:** the `UPDATE` backfills `first_said_at` and `last_said_at` from each row's `created_at` and sets mention count to 1; it is a no-op on subsequent startups. Backfill one `patient_memory_entity` per current/non-superseded row using `subject` as `normalized_name`, `text` as a display label, and `entity_type='person'` for `kind='person'`, otherwise `topic`; use `ON CONFLICT (u_id,memory_id,normalized_name) DO NOTHING`. Do not infer historical links or contradictions from old prose. New extractor output creates explicit entities/links. Keep migration bounded to these small per-patient tables.

The graph query groups entity rows by `(u_id, normalized_name, entity_type)` and joins only active memory rows. Each fact row remains a dated node/evidence item; links are scoped by `u_id`. Cascades from a memory row remove its entities and links, so conversation retention, memory deletion, account deletion, and deletion-ledger replay cannot leave graph text behind. Do not persist raw transcripts or excerpts in graph tables.

For each accepted chat assertion, use the source conversation's server-side `ended_at` (localized for display) for `first_said_at`/`last_said_at`; never trust a model-generated timestamp. Keep one row per conversation/assertion as today. When an equivalent assertion is repeated, update the active equivalent row's last date and increment `mention_count`, while preserving its first date; when distinct assertion history is retained, the dated graph history lists each row. When an explicit new fact replaces an old assertion, set old `superseded_at`, `superseded_by=new.memory_id`; if the model marks it as a contradiction, also set new `contradiction_of=old.memory_id`. Store the replacement and status update in one transaction. Patient edits use the same version/supersede rules and `source='patient'` priority; do not let a chat row override a patient-edited fact without the patient's own correction. Do not supersede on a question because validation rejects it first.

## 3. Write path and question guard

### Extraction

Update both language variants of `AFTER_CHAT_PROMPT` in `app/services/memory.py:454-509`:

- Emit concise **third-person** sentences (“女兒這個週末不會回來看她”), with the named relation/entity in the text; don't leave a first-person pronoun whose referent is ambiguous.
- Extend JSON facts with `entities: [{name, type}]`, `links: [{from, to, relation}]`, and `contradiction_of_subject` only when the patient's own words clearly correct or contradict a current fact. No inference from Reachy's words, prior memory, or speculation. The parser should accept legacy four-field items during rollout, but the writer should request the extended shape.
- Say explicitly: questions, uncertain guesses, hypothetical statements, requests, and model-generated questions are never facts. A direct question is still a question without `問` or `想知道`.
- Preserve current risk-line handling and all existing exclusions (health, medication, doctor/hospital, Reachy, media, transient wishes, weather/news, unidentified people). Ground every candidate in the patient's actual turn(s) with `grounded()` (`memory.py:249+`) before writing.
- Derive mention dates and entity IDs server-side. Never trust model IDs, mention counts, `superseded_by`, or timestamps.

### Code-side validation

Add a direct-question detector in `memory.py` and call it from `lasting()` before `store_facts()`. It must run on folded `text` **and** subject. A starting detector for Traditional Chinese is:

```python
_DIRECT_QUESTION = re.compile(
    r"會不會|是不是|有沒有|要不要|可不可以|能不能|是否|(?:嗎|呢)[？?。！!]*$|[？?]\s*$"
)
```

The patterns catch common direct forms but do not reject plain `不會` or `不是`; tune only with regression cases, not by broadly matching `會`/`是`/`不`. Add tests that **must block**: `女兒會不會回來`, `她是不是要來`, `有沒有打電話`, `你知道嗎`, and `女兒週末不會回來看我？`. Tests that **must pass** this question-specific check: `女兒週末不會回來看我`, `我不會游泳`, `我不是很喜歡吃辣`. These are question-detector cases; the complete existing `lasting()` filters still apply. Verify an explicit negated statement for same subject supersedes the prior fact only when extraction marks it grounded and definite.

Add extraction tests asserting question facts never reach `store_facts`, current active assertion remains after rejection, and a definite contradiction marks the old row superseded with dates and a reciprocal `contradiction_of` pointer. Handle malformed/unknown entity names by dropping the graph enrichment while still allowing a valid grounded fact; an invalid graph must never invalidate/delete an existing fact.

## 4. Read path, latency, and OpenAI boundary

### Small always-on block

Keep `memory.render_block()` (`memory.py:325-357`) and the single session-start injection (`live_session.py:1123-1135`), but reduce the **body** cap from the current 400-character limit to 220 characters (or equivalent small token budget). Always prioritize the patient's chosen call name; then at most two newest/high-confidence dated facts. Format dates as `11/18 說：女兒這個週末不會回來看她` (English: `11/18 said: Her daughter will not visit this weekend`). Don't include link lists, superseded versions, or the graph. This is a compact baseline, not a claim that an old dated note is current forever.

Change the preamble (`memory.py:296-304`) to say: these are private reference notes; if the patient asks about a person/topic in a note, use the relevant note and its date to answer gently and plainly; do not introduce a third party's private matter unprompted; distinguish what the note said from what is known now; say when the note is old/uncertain and ask the patient; accept corrections. This removes the ambiguity that caused the daughter question to be ignored while retaining the no-unsolicited-disclosure rule.

### Targeted read-only recall

Replace the weak matching implementation behind current `get_patient_memory(query)` with a shared `memory.recall_memory(conn, u_id, query, limit=3)`; expose it to GPT-Live as `recall_memory(query)` (keep an alias for `get_patient_memory` during rollout if tool calls are persisted). No embeddings or Chinese open-source models. Normalize Traditional Chinese/English as current `_fold()` does; extract query tokens and known entity aliases; SQL filters to this user's non-superseded/in-use facts, then rank deterministically:

1. exact normalized entity/subject match;
2. entity alias/substring or meaningful token overlap with fact text;
3. recency (`last_said_at`) with a gentle decay, not a hard expiry;
4. mention count as a small tie-breaker, never strong enough to hide a direct entity match.

Return no more than 3 short facts with `text`, `kind`, `subject`, `last_said_at`, `mention_count`, and relevance reason. Cap query to 200 characters and response text to 160 characters per fact. On consent off, return unavailable and no facts. Query the graph only for the selected entity neighborhood, one hop, and only if it improves the match.

- **GPT-Live:** register a read-only `recall_memory(query)` tool through `gpt_live_config.py` and backend dispatch (`tool_registry.py` / `agent_bridge.py`). The instructions should call it when the patient asks what will happen, asks about a known relative/topic, or asks “do you remember/know…?”; answer from returned note/date, state uncertainty, and don't invent current plans. Do not call it for unrelated turns. The current backend memory tool has an 8-second ceiling (`tool_registry.py:82`); give this DB-only lookup a 300 ms SQL statement timeout and 500 ms application timeout. On timeout/error, fail closed to `[]`; never retry or delay unrelated audio. Expected orchestration still costs about 2 seconds, so only explicit relevance triggers the tool.
- **Text chat:** before a reply, run the same local recall against the latest patient turn when a small deterministic relevance check finds a person/topic question; inject at most the same three dated lines into that reply's system context (`conversation.py:750-768`). No second model call. Keep risk and after-chat summary paths free of recall.
- **OpenAI data:** the always-on block gets smaller. A recall tool sends only the user's query (already part of the conversation) and up to three relevant existing notes/dates back to GPT-Live; text chat adds the same bounded selected notes. Never send the full graph, all history, mention chronology, IDs, or extra transcript to OpenAI. The existing post-chat transcript/extraction flow is unchanged except for the prompt/schema; do not add utterance timestamp metadata without the decision in §8.

## 5. API and elderly-friendly graph UI

### API

Add `GET /api/memory/graph` to `app/routers/api_memory.py`, returning only the signed-in patient's data:

```json
{"enabled": true, "nodes": [{"id":"…","label":"女兒","type":"person",
  "facts":[{"text":"女兒這個週末不會回來看她","first_said_at":"2026-11-18",
    "last_said_at":"2026-11-18","mention_count":1,"superseded":false}]}],
 "links":[{"from":"…","to":"…","label":"家人"}]}
```

Return capped nodes (max 20) and links (max 30), sorted by relevance/recency; omit orphan entities, superseded facts from default nodes, and all other users' rows. The tapped node's fact list can include its own dated superseded history, labeled as replaced; don't include deleted rows/tombstones.

| Route | Dependency and limited-mode status | Scope |
|---|---|---|
| `GET /api/memory` | `get_current_user`; already exempt by `("GET","/api/memory")` | own facts, enabled flag |
| `GET /api/memory/graph` | `get_current_user`; **add exact path+method exemption** to limited-mode allowlist and `tests/test_consent_enforcement.py` | own graph/history only |
| `POST /api/memory` | `get_consented_user`; not exempt | add patient's fact |
| `PATCH /api/memory/fact` | `get_consented_user`; not exempt | patient correction/version |
| `DELETE /api/memory/fact`, `DELETE /api/memory?confirm=all` | `get_current_user`; existing deletes exempt | delete data; write tombstone and deletion ledger |
| internal `recall_memory(query)` | no HTTP route; require current memory consent on every call | up to 3 facts for this user's active chat only |

Do not exempt `POST`, `PATCH`, or internal recall. The graph read is consistent with the existing limited-mode view/delete exception; add its exact route to the middleware test, not a broad prefix exemption. Keep the memory notice content/version and hashes in `app/legal/memory/` in sync with the approved date/history and graph description.

### MemoryPanel

Adapt `frontend_source/src/components/MemoryPanel.tsx` and `src/lib/memory-api.ts`. Default view: small responsive SVG radial map, patient node centered, up to 8 person/topic nodes around it; person nodes use a large text label and a simple icon/color, topics use another; solid lines mean “about”, labeled links only when a relation is explicit. If there are more, show a large “More memories” button and a simple list. No force simulation, drag requirement, tiny labels, or zoom-only controls. An accessible list mirrors every visible node and edge.

Tap/click a node (minimum 48 px target) to open a large details panel with short plain sentences, newest first: “11/18 記下：女兒這個週末不會回來看她”; show earlier/replaced notes under “以前記下的事” with both dates. Keep existing edit/delete controls and explicit delete confirmation; deletion remains available when memory is off/limited. Include an empty state and graph-load fallback to the existing grouped list. Do not add a graph library; inline SVG avoids bundle/licence/size cost.

Add `memory.graph`, `memory.graphMore`, `memory.graphLoadFailed`, `memory.graphEmpty`, `memory.nodeDetails`, `memory.saidOn`, `memory.firstSaid`, `memory.lastSaid`, `memory.mentions`, `memory.replaced`, `memory.previousNotes`, `memory.edge.about`, `memory.edge.family`, and `memory.edge.likes` in zh-TW and en using the existing i18n structure (`frontend_source/src/i18n.ts`). Use 11/18 localized date formatting and big text; never rely on color alone.

## 6. Sibling paths and invariants

- `app/services/memory.py`: DDL consumers, validation/grounding, deterministic ranking, dated block, parsing, fact writes, supersede transaction, entity/link writes and deletion cleanup.
- `app/services/after_chat.py`: preserve risk/summary behavior and only commit validated extraction; store date, entity/link, supersede data atomically.
- `app/services/live_session.py`, `app/services/gpt_live_config.py`, `app/services/tool_registry.py`, `app/services/agent_bridge.py`, `app/services/tool_intents.py`: session block, read-only tool schema/dispatch, consent recheck, explicit recall trigger, timeout/fail-closed behavior. No write tool for graph data.
- `app/services/conversation.py`: same top-3 local recall for text replies only; leave risk and summary calls without patient memory.
- `app/routers/api_memory.py`, `frontend_source/src/lib/memory-api.ts`, `frontend_source/src/components/MemoryPanel.tsx`, `frontend_source/src/i18n.ts`: graph API, typed response, accessible radial/list views and translations.
- `sql/init.sql`: repeat-safe schema/backfill as §2. Do not add a migration that only runs once; this file runs every startup.
- `app/routers/api_account.py`: add `patient_memory_entity` and `patient_memory_link` to `EXPORT_TABLES` after `patient_memory`; export order must not rely on SQL FK cascade. Existing `patient_memory` already exports; include dates, mention count, and supersede/contradiction metadata.
- `app/services/deletion_ledger.py`: existing `memory` replay deletes parent `patient_memory` rows by UUID (`:71-74,93-114`). New entity/link FKs must cascade from those rows. Extend replay tests to prove graph rows are gone after replay and account deletion; do not introduce a second identity/ledger format.
- `app/services/memory.py` deletion functions and `api_memory.py`: keep existing `patient_memory_deleted` tombstones for `(u_id,kind,subject)` and 7-day protection against late after-chat re-learning. Delete graph children by cascade in the same transaction. Tombstones must still prevent entity/link recreation from a late job.
- `app/jobs/conversation_retention_job.py`: event fact retention at `:25-29` must cascade its entities/links; confirm no orphan graph rows after the job. Keep event retention 30 days and tombstones 7 days.
- `tests/test_consent_enforcement.py`: exact exemption for `GET /api/memory/graph`; write routes stay protected.
- `CLAUDE.md` “Check-in memory” (`:230+`): document storage dates versus event dates, graph/deletion behavior, validation and tool limits after implementation.
- Preserve notice terms in `app/legal/memory/`, user/account `ON DELETE CASCADE`, export, retention, consent checks, and row/tombstone semantics. A patient deleting a fact must make its graph evidence disappear; deleting all memory must leave no graph labels/links. No future implementation should read all memory when consent is off.

## 7. Phased implementation and verification plan

Implement backend first; frontend only after data/API shape settles. Add tests in the named files within each phase. No new broad test suite is required.

1. **Schema and safe validation (backend).** Add idempotent DDL/backfill and question detector; test legacy backfill behavior, idempotent SQL shape, question positive/negative cases, malformed facts/entities, grounding, and no overwrite on rejected question. Extend `tests/test_memory.py`, `tests/test_after_chat.py`.
2. **Version writes, dates, graph children, deletion.** Add atomic dated writes, duplicate mention updates, explicit contradiction superseding, patient correction precedence, and cascade/ledger/retention/export effects. Extend `tests/test_after_chat.py`, `tests/test_memory.py`, `tests/test_memory_ledger.py`; add endpoint checks in `tests/test_api_memory.py`.
3. **Recall and consent (backend).** Implement ranked SQL-only recall, bounded response, timeout and fail-closed behavior, GPT-Live dispatch/instructions, text-chat top-3 injection, and proof no recall on unrelated turns or without consent. Extend `tests/test_memory.py`, `tests/test_after_chat.py` as relevant, `tests/test_api_memory.py`, `tests/test_consent_enforcement.py`.
4. **Graph API and UI.** Add graph payload/exempt GET checks and UI/i18n interaction, keyboard/accessibility, empty/error states, limits, and deletion refresh. Extend `tests/test_api_memory.py` and `tests/test_consent_enforcement.py`; frontend checks are implementation follow-up, not a reason to change the backend contract.
5. **Docs and release gate.** Update `CLAUDE.md` and memory notice only after the user approves text/privacy choices. Run the requested full suite only during the later implementation task, not during this design task.

Requested later test command (not run for this read-only design task):

```sh
MSYS_NO_PATHCONV=1 docker run --rm -v "C:/medcareai/MedAiCarePlus:/src" -w /src --entrypoint sh medcareai2-app -c "pip install -q pytest httpx; python -m pytest tests -q -p no:cacheprovider"
```

Baseline supplied by the user: **4655 passed + 1 known CONTRACT docs failure**. Do not treat this as re-verified here.

## 8. User decisions (recommended defaults)

1. **Date precision and privacy:** recommend display the local chat date (`11/18`) from server-recorded conversation time, not exact utterance times. Exact matching would require adding timestamps/turn metadata to the model input; approve that separately if needed.
2. **Third-party private notes:** recommend use a daughter's note only when the patient directly asks about her, with gentle attribution and date; never volunteer it. Keep the stricter no-unprompted-private-matters notice/preamble.
3. **Notice wording:** recommend explain that memory shows dated notes and links between people/topics, and that the patient can review/delete them; publish only after reviewing zh-TW and English text/version hashes.
4. **Graph density/history:** recommend 8 visible neighbors and 20-node API cap, one-hop links, and a “More memories” list. Keep superseded dates in the tapped node's history; omit superseded assertions from the default graph.
5. **Recall payload:** recommend top 3 facts, max 160 characters each, only for explicit/relevant questions, with a 500 ms server budget and 300 ms DB timeout. No embeddings and no full graph/history to OpenAI.
