# KLI — Capability Enhancement Programme

**Version:** 2.4 (frozen)
**Date:** 17 December 2026
**Status:** Approved and frozen by the programme owner
**Programme:** KLI and Komova integration

## Freeze record

| Item | Value |
|---|---|
| Frozen version | 2.4 |
| Derived from | Review draft 2.3, with accuracy corrections only |
| Approved by | Programme owner (kgntmr) |
| Freeze date | 17 December 2026 |
| KLI main reference | `e1f01ac` |
| KLI recorded production reference | `0fb3141` |
| Komova recorded production reference | `2900e5e` |
| Digest | SHA-256 in `docs/KLI-PROGRAMME.sha256` |
| Implementation authority | Not granted by this freeze |

Corrections applied to draft 2.3:

- §5.2 baselines restated as 29/47, 24/45 and 23/45, matching the programme brief's 61.7%, 53.3% and 51.1%. The complete-contact objective is stated as 30/45.
- §3.4 ranking corrected to the implemented order: title tier first, identity confidence within a tier.
- §5.2 timing of the manual assessment aligned with the §9 closure requirement.
- §2.2 test count attributed to revision `0fb3141`.
- Wave 1 closure wording corrected. P4.8 review date added to the calendar.
- The shared spreadsheet's address is withheld from this public repository. It is bound in configuration at P4.6.

Change a frozen criterion only through documented owner approval.

---

## 1. Executive assessment

KLI is deployed and operational. Its ability to consistently
identify the correct, reachable decision-maker remains unproven.

The existing architecture provides a strong foundation:

- Multi-source public research.
- Company registry integration.
- Identity matching v2.
- Corporate email prediction.
- Knowledge graph infrastructure.
- Evidence provenance.
- Komova Chat integration.
- Background research workers.
- Excel export.
- Research approval and permission controls.

The primary limitations are:

- Production and main branch divergence.
- Insufficient independently verified accuracy measurements.
- Incomplete reuse of discovered evidence.
- Limited search coverage.
- Incomplete human feedback mechanisms.
- Interrupted-search recovery.
- Missing reviewed-contact synchronisation.
- Insufficient confirmed evidence for machine learning.

The programme will address these limitations while preserving
the existing architecture and previously verified work.

### Programme scope

| Classification | Criteria |
|---|---:|
| Original engineering scope | 27 |
| Initially active | 22 |
| Deferred at approval | 5 |
| Separate manual assessment | 1 |

The programme does not authorise additional operating costs,
paid data providers or unrelated feature development.

No automatic exclusions are permitted. Signed, dated exclusions
under Section 7 remain available.

---

## 2. Investigation findings

### 2.1 Repository and deployment

The investigation recorded the following state on
17 December 2026.

| Component | Recorded state |
|---|---|
| KLI PR #7 | Conflicting draft |
| KLI PR #8 | Head already included in main |
| KLI PR #9 | Merged into main |
| Komova PR #632 | Draft, deployed |
| KLI production revision | 0fb3141 |
| KLI main revision | e1f01ac |
| Komova production revision | 2900e5e |

KLI main is two commits and nine files ahead of the
recorded production release.

Railway's environment named staging serves the live KLI
domain and must therefore be treated as production.

PR #7 requires file-level reconciliation. Its history and
conflicts make direct merging inappropriate.

Review its 14 changed files and manually reapply only
necessary safeguards that remain relevant to this programme.

### 2.2 Existing verification

Previously recorded engineering evidence includes:

- 346 KLI local tests passing at revision 0fb3141,
  as recorded in PR #9.
- KLI hosted validation passing.
- 70 Komova API tests passing.
- 15 Komova web tests passing.
- Komova type checks.
- Browser-based integration checks.

Komova hosted validation requires investigation.

These results establish evidence for the tested revisions.
They do not establish current lead accuracy.

### 2.3 Identity matching

Identity v2 already implements:

- Requested-title prioritisation.
- Employer identity matching.
- Person identity reconciliation.
- Structured employer-page extraction.
- Adaptive follow-up searches.
- Probable candidate classification.
- Executive and operations fallbacks.

Identity v2 remains opt-in.

The programme must establish whether it should become
the default through an independent comparison.

### 2.4 Email verification

Existing components include:

- local_reacher.py
- reacher_evidence.py
- deploy/reacher.compose.yml
- Corporate email pattern discovery.
- Email prediction.
- Mail routing evidence.

Live predicted-address verification remains unavailable
under the existing research restrictions.

The programme will preserve the prohibition on:

- SMTP probing.
- Mailbox enumeration.
- Email sending.
- Unapproved verification providers.
- Paid verification services.

### 2.5 Knowledge graph

KLI already possesses persistent research infrastructure.

The remaining gaps concern:

- Consistent disposition of newly discovered evidence.
- Cross-search identity resolution.
- Human confirmation and correction.
- Company intelligence reuse.
- Employment freshness.
- Source effectiveness attribution.

### 2.6 Search coverage

Eight search and discovery sources have been considered
or implemented.

The programme must evaluate their actual contribution
through independent evidence and equal-budget comparisons.

Provider availability alone does not demonstrate improved
lead discovery.

### 2.7 CRM and Google Sheets

Komova will connect to Google through MCP.

The designated shared workplace is the owner-designated
KLI Google Sheet. Its address is held privately and is not
recorded in this public repository.

- Worksheet: Sheet1
- Tab ID: 0

Google Sheets serves as the operational CRM workspace.

KLI's PostgreSQL knowledge graph remains the authoritative
research and evidence store.

---

## 3. Target architecture

### 3.1 Research flow

```text
Komova Chat
    ↓
Authenticated research request
    ↓
Company identification
    ↓
Research permission and budget validation
    ↓
Existing knowledge graph lookup
    ↓
Public search and source discovery
    ↓
Evidence extraction
    ↓
Identity and employment matching
    ↓
Email and telephone attribution
    ↓
Confidence classification
    ↓
Human review
    ↓
Knowledge graph updates
    ↓
Reviewed Google Sheets synchronisation
```

### 3.2 Feedback flow

```text
Google Sheets correction
    ↓
Change detection
    ↓
Unreviewed suggestion
    ↓
Komova review queue
    ↓
Independent evidence validation
    ↓
Authenticated reviewer decision
    ↓
Knowledge graph correction
    ↓
Improved future searches
```

### 3.3 Architectural principles

- Preserve the existing PostgreSQL architecture.
- Preserve existing row-level security.
- Preserve worker permission boundaries.
- Preserve existing budget enforcement.
- Preserve deterministic identity ranking.
- Reuse existing research infrastructure.
- Avoid introducing a second knowledge graph.
- Avoid introducing additional databases unnecessarily.
- Avoid machine learning until sufficient evidence exists.
- Keep predicted and independently confirmed facts separate.

### 3.4 Identity ranking

Within each results section, candidates are ordered by
title match:

1. Exact requested title.
2. Equivalent title, for example Group Financial Controller.
3. Related title, for example Head of Finance.

Where several requested titles are given, their stated
priority orders candidates within the same tier.

Identity confidence is scored independently. It orders
candidates within a title tier and never places a candidate
above a better title match.

Executives and operations candidates must appear in
separate fallback sections.

Probable matches may appear in the main results with
an explicit confidence classification.

### 3.5 Evidence independence

The following cannot independently corroborate a claim:

- A previous prediction.
- A repeated search result from the same origin.
- A copied article.
- A derivative directory entry.
- An unreviewed spreadsheet correction.
- A previously generated email address.

A prediction must never increase its own confidence
through repeated storage or retrieval.

---

## 4. Acceptance ledger and execution waves

| Wave | Description | Active | Deferred |
|---|---|---:|---:|
| 1 | Release protection and evaluation | 7 | 0 |
| 2 | Knowledge graph and feedback | 6 | 0 |
| 3 | Email verification | 0 | 2 |
| 4 | Search coverage and extraction | 6 | 0 |
| 5 | Optimisation and CRM | 3 | 0 |
| 6 | Future intelligence | 0 | 3 |
| Total | | 22 | 5 |

Every acceptance criterion requires recorded evidence,
the tested revision, expected and actual outcomes,
the applicable denominator and reviewer approval.

A deployment alone cannot establish functional acceptance.

A sample containing zero eligible observations is inconclusive.

---

## Wave 1 — Protect the release and establish a baseline

### Objective

Eliminate release drift, establish independent evaluation,
restore registry operations and verify the complete
production research journey.

### Execution sequence

1. Release reconciliation.
2. Independent comparison.
3. Interrupted-search recovery.
4. Registry and production verification.

Research approval renewal proceeds in parallel.

### P4.7 — Release reconciliation

#### Requirements

- Review PR #7 at file level.
- Retire obsolete changes.
- Preserve relevant safeguards.
- Confirm PR #8 ancestry.
- Confirm PR #9 integration.
- Resolve Komova PR #632.
- Reconcile production revisions with main.
- Record rollback procedures.

#### Acceptance

- All four PR dispositions are documented.
- Production changes are reproducible from approved revisions.
- API and worker revisions are compatible.
- Existing functionality remains available.
- Health and workbook checks pass.
- No unauthorised verification capability is introduced.

### P4.8 — Research approval renewal

#### Requirements

Renew the existing research approval before:

**17 March 2027 at 09:30 UTC**

#### Acceptance

- Owner approval is recorded.
- API and worker use matching renewed authority.
- Rotation is verified.
- Expired permissions fail safely.
- Missing permissions fail safely.
- Existing research restrictions remain enforced.

### P4.1 — Automatic engineering evaluation

#### Requirements

Create repeatable comparisons for significant changes.

Use the existing collection of 524 frozen discovery batches
only after establishing provenance, permission and isolation
from the private benchmark.

Where separation cannot be established, use a clean
independent replacement.

Measure:

- First-choice identity accuracy.
- Top-three identity accuracy.
- Evidence yield.
- Search coverage.
- False confirmations.
- Calls per correct result.
- Provider contribution.

#### Acceptance

- Identical controls reproduce the same results.
- An intentionally introduced regression is detected.
- Results compare against the previous accepted revision.
- The evaluation does not expose BetterContact answers.
- The identity v2 default decision is documented.

### P4.2 — Unseen company evaluation

#### Requirements

Evaluate at least 30 independently adjudicated companies.

Include:

- Manufacturing.
- Wholesale.
- Distribution.
- Negative cases.
- Ambiguous company names.
- Namesakes.
- Subsidiaries.

Exclude overlapping company families, aliases and domains
from development data.

The adjudicator must assess evidence without seeing
the competing predictions.

#### Acceptance

- At least 30 eligible independent companies.
- No company-family overlap.
- Identical search budgets.
- Independent ground truth.
- Documented uncertainty.
- Separate assessment of false confirmations.

### Identity v2 promotion decision

Compare:

1. Legacy identity matching.
2. Deployed identity v2.
3. Merged identity v2.

Promote merged v2 only when:

- The lower bound of the paired 95% confidence interval
  for first-choice improvement against legacy is positive.
- Coverage does not regress against deployed v2.
- First-choice accuracy does not regress against deployed v2.
- Top-three accuracy does not regress.
- No new false confirmations appear.
- A matched live comparison supports the result.

An inconclusive result retains v2 as opt-in.

The evaluation criterion can close without promotion.

### P1.4 — Irish company registry refresh

#### Requirements

- Restore the reviewed companies-only CRO refresh command.
- Confirm registry permissions and licensing.
- Use the existing refresh infrastructure.
- Prevent concurrent execution.
- Preserve the last usable snapshot.
- Schedule a daily refresh at 03:00 UTC, subject to approval.

#### Acceptance

- Successful authorised refresh receipt.
- Successful subsequent scheduled invocation.
- No duplicate entities when source data is unchanged.
- Invalid input preserves the previous snapshot.
- Failed execution generates an observable alert.

### P4.4 — Interrupted-search recovery

#### Requirements

Persist per-batch execution state:

- Intended operation.
- Dispatch state.
- Received result.
- Remaining budget.
- Projection state.

Resume only operations known to be safe.

#### Acceptance

Simulate interruption:

- Before dispatch.
- After dispatch.
- After receiving a result.
- Before publishing a result.

Verify:

- No duplicate research operations.
- No additional unauthorised quota consumption.
- No duplicated results.
- Unknown outcomes remain visible and unresent.
- Cancelled work remains cancelled.
- Revoked research cannot resume.

### P1.5 — End-to-end production testing

#### Requirements

Use an authorised owner session and independent,
non-benchmark companies.

Test the complete journey:

Komova Chat → KLI → Worker → Evidence → Results → Excel

#### Acceptance

- At least one real named decision-maker.
- Independently supported employer and role.
- Correct confidence classification.
- Correct handling of fallback candidates.
- Successful workbook generation.
- Successful blocked or empty-result handling.
- No cross-account access.
- No unauthorised external writes.

### Wave 1 closure

All seven active criteria must pass.

The identity v2 default decision must be recorded,
including a decision to retain opt-in status.

---

## Wave 2 — Continuous learning and knowledge graph

### Objective

Make independently supported research reusable,
correctable and useful in future searches.

Synthetic offline preparation may begin following
programme approval.

Live execution requires Wave 1 closure and renewed
research authority.

### P2.1 — Automatic knowledge graph updates

Classify every discovered observation according to its
permitted purpose and retention category before storage.

Record permitted evidence with:

- Source.
- Source family.
- Confidence.
- Discovery date.
- Applicable expiry.
- Evidence classification.
- Review status.
- Supporting provenance.

#### Acceptance

- Every test observation receives an explicit disposition.
- Unreviewed evidence cannot become trusted automatically.
- Temporary evidence expires without requiring another search.
- Expired observations cannot influence future research.
- Independently supported reviewed facts remain available
  within their authorised retention periods.

### P2.2 — Cross-search deduplication

Implement reversible identity resolution using:

- Name variations.
- Employer aliases.
- Professional profiles.
- Reviewed identity links.
- Employment history.
- Supporting evidence.

#### Acceptance

- Known duplicate identities resolve consistently.
- Hard-negative namesakes remain separate.
- Subsidiaries remain distinguishable.
- Employment changes preserve historical context.
- Incorrect merges can be reversed.
- Expired temporary identifiers are never reused.

### P2.3 — Human feedback loop

Implement authenticated Komova review actions:

- Confirm.
- Reject.
- Correct.

Every action must reference a specific evidence record
and its current revision.

#### Acceptance

- Decisions persist within authorised retention.
- Repeated actions are idempotent.
- Stale revisions cannot overwrite newer decisions.
- Unauthorised actions are rejected.
- Corrections require independent supporting evidence.
- Predictions cannot become published facts automatically.

This criterion is a mandatory dependency of P4.6.

### P2.4 — Persistent company intelligence

Record reviewed company intelligence including:

- Legal names.
- Trading names.
- Alternative domains.
- Parent companies.
- Subsidiaries.
- Organisational units.
- Regional relationships.
- Observed corporate email conventions.
- Relevant validity dates.

#### Acceptance

- Subsequent searches reuse eligible reviewed intelligence.
- Former domains cannot establish current employment.
- Unrelated subsidiaries do not inherit company patterns.
- Predictions do not become observed email examples.
- Conflicting evidence produces abstention or review.

### P2.5 — Source performance tracking

Measure the contribution of:

- Search engines.
- Source families.
- Query strategies.
- Website extraction.
- Directories.
- Professional profiles.

Track:

- Discovery yield.
- Accuracy among reviewed results.
- Unresolved share.
- Incremental evidence.
- Calls per correct contact.

#### Acceptance

- Duplicate origins receive a single independent vote.
- Reviewed outcomes reconcile with source attribution.
- Unreviewed results remain unknown.
- Missing labels do not count as successes or failures.

### P2.6 — Employment freshness

Maintain dated employment evidence and recheck
stale or conflicting roles.

Detect:

- Departure.
- Promotion.
- Employer change.
- Concurrent positions.
- Rehire.

#### Acceptance

- Confirmed departures retire outdated roles.
- Dependent contact channels are re-evaluated.
- Historical roles remain distinguishable from current roles.
- A missing webpage alone cannot establish departure.
- Reviewed history survives within authorised retention.

### Mandatory retention policy

#### Incidental non-targets

People outside the permitted research scope.

- Discard immediately.
- No persisted personal record.
- No stored name digest.
- No person-specific locator.

#### Non-winning candidates

Potentially relevant people who are neither selected
for a permitted review surface nor independently accepted
as reviewed evidence.

Prefer immediate disposal.

Where essential for same-request duplicate or conflict
checking, retain only:

- A request-specific keyed digest.
- A non-identifying locator where necessary.
- An expiry timestamp.

Maximum retention is 24 hours from first observation,
or earlier upon request closure, withdrawal or policy expiry.

Hashed identifiers remain personal data.

Prohibited uses include:

- Cross-search reuse.
- Training.
- Corroboration.
- CRM export.

#### Reviewable candidates

This category includes:

- Requested-title matches.
- Probable matches.
- Explicit review-list entries.
- Executive fallbacks.
- Operations fallbacks.
- Pending Google Sheets corrections.

Maximum retention is seven days from first capture,
subject to shorter applicable restrictions.

Search completion does not terminate the review window.

Rejected or expired candidate details must be removed.

#### Reviewed evidence

Only explicitly accepted, independently supported facts
may enter trusted history.

Retention must follow the approved claim-specific and
source-specific periods.

Every retained fact requires an applicable expiry.

No indefinite default retention is permitted.

#### Retention verification

Use a controlled clock to verify behaviour at:

- Creation.
- 24 hours.
- Seven days.
- Earlier policy expiry.
- Withdrawal.
- Suppression.

Verify cleanup without subsequent searches.

Inspect logs, caches and temporary records for leaked
identifiers.

Replaying a record must never extend its lifetime.

### Wave 2 closure

Demonstrate a complete trace covering:

- Discovery.
- Classification.
- Review.
- Correction.
- Repeated search.
- Reviewed evidence reuse.
- Expiry.
- Revocation.

All six active criteria must pass.

---

## Wave 3 — Email verification

**Status: Deferred at programme approval**

### P1.2 — Predicted email verification

Existing Reacher components remain preserved.

Live verification is deferred because the current research
rules prohibit SMTP probing.

Re-entry requires:

- Explicit approval of a revised verification policy.
- Appropriate legal and privacy review.
- An authorised operating environment.
- A documented verification method.
- Separate approval of any additional costs.

### P1.3 — Catch-all detection

Deferred because no approved independent source of real
mailbox-verification receipts has been established.

KLI must continue distinguishing:

- Published address.
- Predicted address.
- Independently verified address.
- Invalid address where supported.
- Catch-all where supported.
- Inconclusive evidence.

Mail routing alone cannot establish mailbox validity.

### Wave 3 closure

Both criteria remain deferred.

Neither receives engineering completion credit.

---

## Wave 4 — Search coverage and extraction

### Objective

Increase the proportion of companies for which KLI can
identify the correct decision-maker and attributable
business contact details.

### P3.1 — Activate additional search sources

Evaluate the eight existing or proposed sources:

1. Mwmbl.
2. You.com.
3. Parallel.
4. SearXNG.
5. GDELT.
6. Common Crawl.
7. Wayback Machine.
8. YaCy.

Distinguish search engines from archives, indexes
and discovery locators.

#### Acceptance

- Each source has a documented operational assessment.
- At least one additional productive discovery source
  demonstrates unique evidence.
- Equal-budget comparisons demonstrate incremental value.
- Provider restrictions and quotas remain respected.
- No additional operating costs are introduced.

### P3.2 — Self-hosted SearXNG

Deploy using an approved existing no-cost environment.

Requirements:

- Private access.
- Controlled source configuration.
- Rate limiting.
- Health monitoring.
- Failure isolation.
- Existing research-policy enforcement.

#### Acceptance

- Private instance is operational.
- Unauthorised access is rejected.
- Failure does not interrupt the entire research pipeline.
- Incremental evidence is demonstrated.
- Hosting introduces no additional approved-cost dependency.

### P3.3 — Automatic domain discovery

Improve recognition of:

- Trading names.
- Alternative company names.
- Regional domains.
- Parent-company relationships.
- Corporate websites.
- Domain ownership evidence.

#### Acceptance

- Fewer eligible searches are blocked by missing domains.
- Incorrect company-domain associations do not increase.
- Ambiguous cases remain unresolved or enter review.
- Subsidiaries are independently scoped.

### P3.4 — Advanced website extraction

Activate and evaluate:

- Linked biographies.
- Leadership pages.
- Structured employer pages.
- Team directories.
- Persistent authorised role indexing.
- Relevant internal website links.

#### Acceptance

- Additional independently supported roles are discovered.
- Repeated searches reuse eligible evidence.
- Repeated searches require equal or fewer fetches.
- Extraction respects source and retention restrictions.

### P3.5 — Direct telephone discovery

Improve attribution of:

- Named business telephone numbers.
- Direct office lines.
- Business mobile numbers.
- Departmental telephone numbers.
- Shared switchboards.

#### Acceptance

- Shared switchboards are never presented as personal
  direct numbers.
- Website footer numbers remain company-level evidence
  unless independently attributed.
- Direct-number classification passes labelled positive
  and negative cases.

### P3.6 — LinkedIn and professional profile matching

Strengthen public profile reconciliation using:

- Person identity.
- Employer identity.
- Current employment.
- Requested title.
- Relevant role history.
- Profile consistency.

#### Acceptance

- First-choice accuracy improves on the predefined cohort.
- Top-three performance does not regress.
- Wrong-employer profiles remain unconfirmed.
- Namesakes and historical employees are handled correctly.
- Existing research restrictions remain enforced.

### Wave 4 closure

Demonstrate measurable incremental evidence and improved
selection quality under comparable search budgets.

All remaining active criteria must pass.

---

## Wave 5 — Optimisation, reporting and CRM

### Objective

Improve research efficiency and make reviewed results
operationally useful inside Komova.

### P4.3 — Search budget optimisation

Use reviewed historical performance to choose search
strategies.

Consider:

- Correct contacts per permitted call.
- Incremental information value.
- Company characteristics.
- Source effectiveness.
- Historical failure rates.
- Remaining research budget.

Preserve deterministic fallback behaviour and limited
exploration for providers with insufficient history.

#### Acceptance

Demonstrate either:

- Fewer calls for equivalent correct-contact yield.
- More correct contacts for equivalent call volume.

Additionally:

- No reduction in precision.
- No budget cap violations.
- No starvation of insufficiently represented company groups.

### P4.5 — Lead quality dashboard

Provide Komova reporting for:

- Companies requested.
- Eligible companies.
- Companies attempted.
- Blocked companies.
- Unresolved companies.
- Decision-makers identified.
- Reviewed decision-makers.
- Published emails.
- Predicted emails.
- Independently verified emails.
- Direct telephone numbers.
- Professional profiles.
- Source performance.
- Calls per correct contact.
- Review coverage.

#### Acceptance

- Every reported count reconciles with authorised evidence.
- Pending and reviewed results are separate.
- Unknown values remain distinguishable from zero.
- Browser metrics do not persist unnecessary personal data.

### P4.6 — Reviewed Google Sheets synchronisation

#### Destination

- Owner-designated KLI Google Sheet. Its address is held
  privately and bound in configuration, not in this repository.
- Worksheet: Sheet1
- Tab ID: 0
- Connection: Komova Google MCP account

#### Dependencies

- Wave 2 accepted.
- P2.3 accepted.
- Explicit Google read permission.
- Explicit Google write permission.
- Approved field mapping.
- Verified workbook and worksheet identity.

#### Outbound synchronisation

Export reviewed contacts only.

Preserve:

- Existing spreadsheet ownership.
- Outreach status.
- Sales notes.
- Formulas.
- Manually maintained operational fields.

Prevent:

- Duplicate exports.
- Unreviewed contact exports.
- Benchmark data exports.
- Accidental overwrites.
- Writes to substituted worksheets.

#### Inbound synchronisation

Automatically detect changes to mapped KLI fields.

Eligible correction fields include:

- Contact name.
- Employer.
- Job title.
- Business email.
- Business telephone.
- Professional profile.

Every detected eligible correction must enter the
P2.3 review queue as an unreviewed suggestion.

Each suggestion must contain:

- Workbook identifier.
- Worksheet identifier.
- Stable opaque row key.
- KLI base revision.
- Observed row revision.
- Changed fields.
- Observation timestamp.
- Source classification.

Never use spreadsheet row position as contact identity.

Where cell revisions are unavailable, generate a
server-side revision from the mapped values.

#### Trust boundary

The following do not establish trusted approval:

- Spreadsheet edit access.
- Google account identity.
- Last editor information.
- An approval column.
- MCP connectivity.
- A manually entered confirmation value.

Only authenticated KLI review with independent supporting
evidence can promote a correction into trusted history.

#### Ignored changes

- Outreach status.
- Sales notes.
- Task assignments.
- Formatting.
- Ownership changes.
- Unrelated operational fields.

Mixed changes must route only mapped contact corrections.

#### Conflict handling

Quarantine:

- Missing row keys.
- Duplicate row keys.
- Altered identifiers.
- Deleted rows.
- Stale revisions.
- Conflicting revisions.

A deleted spreadsheet row cannot establish that a person
has left their employer.

Never execute spreadsheet formulas or instructions
as research commands.

#### Acceptance

Test:

- Unknown editor.
- Apparent owner.
- Forged approval.
- Outreach-only edit.
- Mixed edit.
- Reordered row.
- Replayed correction.
- Rejected correction.
- Deleted row.
- Stale revision.
- Revoked permission.
- Failed write.

Require:

- One pending suggestion per distinct valid correction.
- Zero trusted changes before review.
- Zero suggestions from sales-only edits.
- One accepted correction reflected in the next search.
- One accepted correction reflected in the next export.
- No duplicated records.
- Reversible export.
- Revocation stops both directions.

### Wave 5 closure

Demonstrate an authenticated, reversible, end-to-end
operational journey covering research, review, export,
correction and subsequent reuse.

---

## Wave 6 — Future intelligence

**Status: Deferred at programme approval**

### P5.1 — Lightweight identity-ranking model

Use accumulated, independently confirmed evidence
to evaluate a lightweight ranking model.

### P5.2 — Search strategy prediction

Predict which permitted sources and query strategies
are likely to provide useful evidence for a company.

### P5.3 — Company prioritisation

Prioritise companies according to the likelihood of
identifying a reachable decision-maker.

### Re-entry conditions

Before beginning machine learning:

- Establish sufficient independently reviewed outcomes.
- Establish sufficient independent company searches.
- Separate training, validation and evaluation companies.
- Establish statistical power for the intended comparison.
- Establish a deterministic baseline.
- Obtain appropriate data-use approval.
- Obtain explicit programme re-entry approval.

An illustrative paired comparison for a five-percentage-
point improvement with 80% power and approximately
20% discordance requires roughly 627 independent pairs
for evaluation alone.

This is illustrative and does not establish a universal
training threshold.

Machine learning remains deferred until evidence supports
a credible implementation and evaluation.

---

## 5. Measurement and benchmark contract

### 5.1 Engineering evaluation

Use independent, permitted data.

Measure:

- Correct first-choice decision-makers.
- Correct top-three decision-makers.
- Employer attribution.
- Current employment.
- Direct contact attribution.
- Provider contribution.
- Search efficiency.
- False confirmations.
- Unresolved cases.

Engineering reachability requires an independently
attributed, current direct business contact channel.

Predicted email addresses alone do not establish
engineering reachability.

### 5.2 P1.1 — Manual BetterContact assessment

The existing 47-record BetterContact dataset remains
completely isolated from KLI.

It is excluded from the engineering acceptance denominator.

The final assessment will be conducted manually once,
after all active criteria have been accepted and before
programme closure.

#### Prohibited uses

- Model training.
- Search optimisation.
- Automated benchmarking.
- Development fixtures.
- Automated regression testing.
- Knowledge graph ingestion.
- CRM ingestion.
- Prompt tuning.
- Candidate selection adjustments.

#### Procedure

1. Freeze the final deployed revision.
2. Generate independent KLI predictions.
3. Freeze the predictions before accessing answers.
4. Compare the results manually.
5. Record exact matches and disagreements.
6. Report uncertainty.
7. Record prior exposure limitations.

#### Historical objectives

| Metric | Historical baseline | Objective |
|---|---:|---:|
| Decision-maker matching | 29/47 (61.7%) | 38/47 (80.9%) |
| Email matching | 24/45 (53.3%) | 32/45 (71.1%) |
| Complete contact matching | 23/45 (51.1%) | 30/45 (66.7%) |
| Paid providers | 0 | 0 |

The objectives are the smallest counts that meet the
80%, 70% and 65% programme targets.

These are empirical objectives rather than engineering
acceptance gates.

Report:

- Decision-maker agreement out of 47.
- Email agreement out of 45.
- Complete contact agreement out of the same 45
  eligible references.
- Published email agreement.
- Predicted email agreement.
- Independently verified email agreement.
- Engineering reachability separately.

For example, 38 matches out of 47 represents 80.9%,
with an approximate 95% Wilson interval of 67.5–89.6%.

The small dataset limits statistical certainty.

A matching predicted email may count toward manual
email agreement while remaining ineligible for
engineering reachability.

---

## 6. Risk and blocker register

| ID | Risk | Mitigation |
|---|---|---|
| R1 | Production runs through staging | Treat staging as production |
| R2 | Release divergence | Reconcile revisions before deployment |
| R3 | Research approval expiry | Early renewal and enforced shutdown |
| R4 | Registry permission unavailable | Obtain documented authority |
| R5 | Free SearXNG hosting unavailable | Evaluate existing infrastructure |
| R6 | Insufficient independent labels | Reserve adjudication capacity |
| R7 | Predicted evidence reinforcing itself | Enforce independent provenance |
| R8 | Incorrect identity merges | Reversible identity links |
| R9 | Excessive personal-data retention | Classification and automatic expiry |
| R10 | Untrusted spreadsheet edits | Mandatory authenticated review |
| R11 | Google write permission unavailable | Explicit access verification |
| R12 | Uncertain interrupted requests | Resume known-safe operations only |
| R13 | Machine learning overfitting | Defer until sufficient evidence exists |
| R14 | Benchmark contamination | Isolated final manual assessment |
| R15 | Additional operating costs | Explicit approval required |

### Decision calendar

All dates are proposed targets in UTC.

| Date | Decision or activity |
|---|---|
| 17 December 2026 | Programme approved; five initial deferrals recorded |
| 8 January 2027 | Release reconciliation target |
| 8 January 2027 | Submit renewal request |
| 8 January 2027 | Assign independent adjudicator |
| 11 January–12 February | Independent company evaluation |
| 29 January | Review registry permission (P1.4) |
| 29 January | Review free SearXNG hosting (P3.2) |
| 12 February | Identity v2 default decision |
| 12 February | Verify MCP read access and mapping |
| 15 February | Escalate unresolved renewal |
| 15–26 February | Interrupted-search recovery |
| 1 March | Verify Google write permission (P4.6) |
| 1 March | Verify authorised owner session (P1.5) |
| 1–10 March | Consolidated Wave 1 acceptance |
| 10 March | Research renewal target |
| 17 March, 09:30 | Existing research approval expiry; P4.8 review date |

### Independent review capacity

Reserve six independently adjudicated companies per week
for five weeks.

Total minimum capacity is 30 companies.

Assign the reviewer before starting the evaluation.

If capacity is unavailable, revise the schedule.
Automatic labels cannot replace independent adjudication.

### Scheduling beyond 17 March 2027

At actual Wave 1 closure, the programme owner must set
start, verification and decision dates for the remaining
15 initially active criteria.

| Wave | Active criteria | Earliest execution |
|---|---:|---|
| Wave 2 | 6 | Wave 1 closure and renewed authority |
| Wave 4 | 6 | Wave 2 acceptance |
| Wave 5 | 3 | Wave 4 acceptance |

Synthetic offline Wave 2 preparation may start earlier
following programme approval.

If research approval is not renewed:

- Stop covered live research at expiry.
- Publish provisional blocked dates.
- Record the next renewal review.
- Continue only permitted offline work.
- Rebase live dates when authority is restored.

Excluding P4.8 cannot authorise live research.

---

## 7. Programme governance and closure

### 7.1 Scope freeze

Following explicit approval, freeze:

- Original 27 engineering criteria.
- Initial 22 active criteria.
- Five named deferrals.
- Target architecture.
- Acceptance requirements.
- Dependency sequence.
- Measurement methodology.
- Retention requirements.
- Existing operating-cost restrictions.

No additional features may be introduced during the
programme without explicit approval.

### 7.2 Initial deferrals

| ID | Capability | Reason |
|---|---|---|
| P1.2 | Predicted email verification | SMTP restrictions |
| P1.3 | Catch-all detection | No approved receipt source |
| P5.1 | Identity-ranking model | Insufficient evidence |
| P5.2 | Search strategy prediction | Insufficient evidence |
| P5.3 | Company prioritisation | Insufficient evidence |

### 7.3 Signed exclusion protocol

No automatic exclusions.

Signed, dated exclusions under this section remain available.

An unresolved external dependency may be removed from
the active denominator only through a separate signed
programme-owner decision at or after its review date.

Eligible external blockers include:

- P1.4 — Registry permission.
- P3.2 — Approved free hosting.
- P4.6 — Google write permission.
- P1.5 — Authorised owner session.
- P4.8 — Research approval renewal.

Each exclusion must record:

- Criterion identifier.
- External dependency.
- Review date.
- Attempted resolution.
- Unavailable alternatives.
- Impact on dependent criteria.
- Operational restrictions.
- Re-entry conditions.
- Responsible owner.
- Signature.
- Effective date.
- Previous and revised denominators.

The following do not qualify:

- Engineering defects.
- Failed acceptance tests.
- Incomplete implementation.
- Insufficient engineering time.
- Unfavourable performance results.

An exclusion cannot grant missing authority, remove a
safety requirement or implicitly exclude another criterion.

### 7.4 Engineering ownership

| Cluster | Responsibility |
|---|---|
| Release engineering | Revisions and deployment |
| Evaluation | Independent accuracy measurement |
| Research operations | Registry and worker reliability |
| Knowledge graph | Evidence and identity persistence |
| Review | Human feedback and corrections |
| Discovery | Search coverage |
| Extraction | Contact attribution |
| Optimisation | Search efficiency |
| Komova integration | Dashboard and Sheets |

### 7.5 Pull request discipline

Use one pull request per coherent, independently
reviewable group of related changes.

Suggested groups:

- Release reconciliation.
- Independent evaluation.
- Registry operations.
- Interrupted-search recovery.
- Knowledge graph and identity.
- Human review.
- Source acquisition.
- Contact extraction.
- Metrics and budget optimisation.
- Bidirectional Google Sheets synchronisation.

Combine tightly coupled changes where appropriate.

Split changes where repositories, risks or rollback
boundaries materially differ.

### 7.6 Verification discipline

Conduct one consolidated, proportional verification
pass per completed execution wave.

Include applicable:

- Unit tests.
- Integration tests.
- Adversarial fixtures.
- Real database permission checks.
- Browser tests.
- Deployment evidence.
- Independent performance comparisons.

Reuse previously verified evidence where unaffected.

Following failures, rerun failed tests and affected
dependencies.

Avoid repeated full verification for administrative
checkpoints.

### 7.7 Evidence and progress tracking

Each accepted criterion must record:

- Identifier.
- Tested revision.
- Expected result.
- Actual result.
- Applicable denominator.
- Evidence location.
- Reviewer.
- Acceptance date.

Only accepted criteria count toward engineering progress.

Deferred, blocked and excluded criteria receive no
completion credit.

Previously accepted work may only be reopened following
evidence of a defect, regression or material dependency.

---

## 8. Exact first execution directive

Upon explicit implementation authority from the programme owner:

> Begin with P4.7.
>
> Recheck changes since the recorded revisions.
>
> Compare PR #7's file changes against current main.
> Recommend retirement and isolate only necessary
> in-scope safeguards for manual reapplication.
>
> Confirm PR #8 ancestry, PR #9 integration and
> Komova PR #632 disposition.
>
> Record production revisions, permissions, operational
> dependencies and rollback evidence.
>
> Do not restore branches, merge, close drafts or deploy
> without the required authority.
>
> Proceed to the independent identity comparison once
> release reconciliation is established.
>
> Maintain research renewal on its separate calendar.

---

## 9. Programme completion definition

Let E represent the number of distinct initially active
criteria subsequently excluded through effective signed
decisions.

The active acceptance denominator is:

    22 − E

Report both:

    Accepted engineering criteria / 27

    Accepted active criteria / (22 − E)

Full programme closure requires:

- Every remaining active criterion accepted.
- Every wave supported by verification evidence.
- All material operational risks resolved or explicitly
  recorded under an approved exclusion.
- No unresolved active safety defect.
- Production authority verified or suspension declared.
- Knowledge graph retention requirements verified.
- No unauthorised operating costs.
- No benchmark contamination.
- One separate final manual BetterContact assessment.
- A final engineering and empirical performance report.
- Explicit programme-owner acceptance.

A reduced-scope closure must identify every excluded
and deferred capability.

Excluded capabilities cannot be described as delivered.

A zero denominator cannot establish programme completion.

---

## 10. Approval status

| Item | Status |
|---|---|
| Investigation | Recorded |
| Proposed architecture | Frozen |
| Acceptance ledger | Frozen |
| Decision calendar | Frozen as proposed targets |
| Initial active denominator | 22 |
| Initial deferred criteria | 5 |
| Manual benchmark | Separate |
| Programme approval | Approved, 17 December 2026 |
| Architecture freeze | Frozen, 17 December 2026 |
| Implementation authority | Pending |
| Implementation | Not started |

**End of KLI Capability Enhancement Programme v2.4 (frozen)**
