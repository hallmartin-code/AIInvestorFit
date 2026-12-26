# TEN Capital — AI Investor Fit Score

A production-ready Python application that scores how well a startup matches an
investor's stated investment thesis, explains the reasoning behind the score,
and produces a one-page **Investment Thesis Match** PDF plus a structured
machine-readable record for TEN Capital's investor intelligence store.

The system is built around one principle: **explainable investment reasoning,
not black-box scoring.** Every point awarded carries a rationale, every extracted
value carries the slide it came from, and every hard mandate constraint is
evaluated separately from the weighted score so a violation can never hide
behind a high number.

---

## Contents

- [What it does](#what-it-does)
- [Installation](#installation)
- [Quick start](#quick-start)
- [The web app](#the-web-app)
- [The command line](#the-command-line)
- [How scoring works](#how-scoring-works)
- [Hard constraints](#hard-constraints)
- [Confidence](#confidence)
- [The Claude API integration](#the-claude-api-integration)
- [Email notifications](#email-notifications)
- [Deploying to Railway](#deploying-to-railway)
- [The report structure template](#the-report-structure-template)
- [Data provenance](#data-provenance)
- [Consent and data handling](#consent-and-data-handling)
- [Inputs](#inputs)
- [Outputs](#outputs)
- [Tuning the model](#tuning-the-model)
- [Architecture](#architecture)
- [Testing](#testing)
- [Extending](#extending)
- [Limitations](#limitations)

---

## What it does

1. Collects an investor's mandate, return profile, strategic interests,
   exclusions and portfolio (form, JSON, CSV, or the API-ready data model).
2. Ingests a startup from a pitch deck (PDF/PPTX), a JSON profile, or manual entry.
3. Scores eight dimensions of fit out of 100, each with its own rationale.
4. Evaluates hard mandate constraints separately: **PASS / REVIEW / FAIL**.
5. Analyses portfolio overlap, conflict risk and diversification impact.
6. Generates the likely investor objections and the diligence priorities.
7. Recommends an action and states why.
8. Renders a one-page PDF and a structured JSON record.

It also ranks **many startups for one investor** and — using the same engine —
**many investors for one startup**.

---

## Installation

Requires **Python 3.11+**.

```bash
git clone <your-repo-url>
cd AIInvestorFit

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

pip install -r requirements.txt
cp .env.example .env             # optional; all values have defaults
```

Verify the install:

```bash
python -m pytest investment_thesis_matcher/tests -q
```

---

## Quick start

Run the bundled example end to end. It writes a PDF, a JSON record, a
multi-company ranking and a reverse (one startup → many investors) ranking:

```bash
python -m investment_thesis_matcher.cli demo
```

```
Stratus Clinical, Inc. -> Meridian Health Ventures
  Fit score      : 95 / 100
  Constraints    : PASS
  Confidence     : 100%
  Recommendation : HIGH PRIORITY INTRODUCTION
  PDF            : .../output/Stratus_Clinical__Inc__Meridian_Health_Ventures.pdf
  JSON           : .../output/Stratus_Clinical__Inc__Meridian_Health_Ventures.json

Multi-company ranking:
  1. Stratus Clinical, Inc.      94.9  PASS    HIGH PRIORITY INTRODUCTION
  2. Vantage Cardio, Inc.        45.0  FAIL    DO NOT INTRODUCE
  3. Meadowlark Health           45.0  FAIL    DO NOT INTRODUCE
  4. Brightloom Robotics GmbH    27.8  FAIL    DO NOT INTRODUCE
```

Sample outputs are checked in under
[`investment_thesis_matcher/examples/sample_output/`](investment_thesis_matcher/examples/sample_output/).

---

## The web app

```bash
streamlit run investment_thesis_matcher/app.py
```

Two surfaces over one engine.

### The analyzer — the front door

The TEN Capital one-pager design: dark navy ground, the tri-colour logo mark and
its matching ambient glow, a gradient hairline across the card, and the
Sora / Inter / JetBrains Mono type stack. Pick or upload an investor's mandate,
drop in a deck, and get a thesis-fit score with the recommendation and the
reasons behind it, as a PDF, an editable Word report and a JSON record.

```
┌──────────────────────────────────────┐
│  ● AI INVESTOR FIT SCORE             │
│  Pitch Deck → Investor Thesis Fit    │
│                                      │
│  INVESTOR MANDATE                    │
│  [ Meridian Health Ventures      ▾ ] │
│  (or upload the investor's own .json │
│   / .csv mandate right here)         │
│                                      │
│  PITCH DECK OR EXECUTIVE SUMMARY     │
│  ┌ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┐  │
│    Click to choose a document        │
│    .pdf · .pptx · .docx · up to 40MB │
│  └ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ─ ┘  │
│                                      │
│  [  Score against this mandate   ]   │
│                                      │
│  …emailed to Info@tencapital.group   │
│  ( Claude claude-opus-5-5 )( Email on )│
└──────────────────────────────────────┘
```

Four things were added to the original design, each earning its place:

| Addition | Why |
|---|---|
| **Mandate picker** | The engine scores against a specific investor. An investor can upload their own mandate (.json profile, or a CSV / flat JSON with columns such as `name, firm, stages, sectors, geographies, check_min, check_max`); saved mandates from the database follow, then fictional examples across health tech, agtech, fintech, climate and enterprise software / AI. |
| **Staged progress** | A full run takes 90–120 seconds. Four steps — reading, scoring, writing, emailing — light up in sequence so it never looks hung. |
| **Result state** | Score, constraint status, recommendation and data confidence as tri-colour tiles, the rationale, an expander with the fit and concerns, three downloads (PDF to share, Word to edit, JSON record for systems), and the email confirmation with its message id. |
| **Capability chips** | `Claude claude-opus-5-5` / `Email on` sit under the fold. A deployment missing a key says so on screen instead of silently degrading. |

The disclosure line and the accepted formats are rendered from live settings, so
the page cannot promise something the configuration does not do.

### The console — the workbench

One click away, behind **Open the full console**: the seven tabs for investor
profile, mandate, portfolio, per-field provenance review, multi-company ranking,
the PDF and the JSON record.

| Tab | What it does |
|---|---|
| **1. Investor Profile** | Identity, contact details, consent capture |
| **2. Mandate** | Stages, sectors, geographies, cheque, ownership, returns, strategic interests, exclusions, and the *constraint level* of each dimension |
| **3. Portfolio** | Editable holdings table, plus CSV import |
| **4. Startups** | Upload documents or JSON, inspect every extracted field with its source and provenance, override anything manually |
| **5. Match Analysis** | Ranked results table, then the full analysis for the selected company |
| **6. PDF Report** | Download or email the one-page report |
| **7. JSON Export** | Inspect and download the TEN Capital record, or save it to the database |

### Brand assets and the favicon

The tab icon, the header mark and the PWA icons are one artwork, generated into
the app's public directory:

```
investment_thesis_matcher/static/     ← Streamlit serves this at /app/static/
├── favicon.svg              vector, modern browsers
├── favicon.ico              multi-resolution, legacy
├── favicon.png              512px master
├── favicon-{16,32,48,64,180,192,512}.png
└── site.webmanifest         PWA name, colours, maskable icon
```

They are wired in three places, each doing a different job:

| Where | What it covers |
|---|---|
| `st.set_page_config(page_icon=...)` in `app.py` | The browser tab icon Streamlit actually uses |
| `<link rel="icon">` / `apple-touch-icon` / `manifest` in `ui/theme.py` | High-DPI, iOS home screen, installable-app metadata |
| Inline SVG in the header lockup | The mark next to "TEN CAPITAL NETWORK", sized by CSS |

Static serving is enabled in `.streamlit/config.toml`. Note that Streamlit serves
`static/` relative to the **main script's directory**, not the repo root — which
is why the public directory sits inside the package next to `app.py`.

Regenerate everything with:

```bash
python tools/build_brand_assets.py
```

The mark is drawn from geometry (three round-capped arcs at 120°, each with a
head inside its curve), so the SVG and every PNG come from one set of numbers
and cannot drift. **It is a reconstruction of the logo, not the original
artwork.** To use the real file instead:

```bash
python tools/build_brand_assets.py --source path/to/ten-capital-mark.png
```

That regenerates every size from the supplied image and skips the drawing
entirely. A test asserts the committed SVG still matches the generator, so a
stale asset fails the build rather than shipping quietly.

### A note on the styling

Streamlit has no public theming API beyond colours, so
[`ui/theme.py`](investment_thesis_matcher/ui/theme.py) styles it through internal
`data-testid` attributes. Those are not a stable contract, so every such selector
lives in that one file and `streamlit` is pinned in `requirements.txt`. If the
app ever renders unstyled after an upgrade, that file is the only thing to fix.

---

## The command line

```bash
# One investor, one startup (deck or JSON)
python -m investment_thesis_matcher.cli match \
    --investor investment_thesis_matcher/examples/investor_profile.json \
    --startup  path/to/deck.pdf \
    --save                      # optional: persist to SQLite

# One investor, many startups — ranked
python -m investment_thesis_matcher.cli batch \
    --investor investment_thesis_matcher/examples/investor_profile.json \
    --startups path/to/decks/ investment_thesis_matcher/examples/startups_batch.json \
    --all-pdfs

# One startup, many investors — the reverse workflow
python -m investment_thesis_matcher.cli investors \
    --startup  investment_thesis_matcher/examples/startup_profile.json \
    --investors investment_thesis_matcher/examples/investor_profile.json \
                investment_thesis_matcher/examples/investor_profile_corporate.json

# The bundled example
python -m investment_thesis_matcher.cli demo

# The blank report structure template
python -m investment_thesis_matcher.cli template --fields

# Verify the Claude API key, model and connectivity
python -m investment_thesis_matcher.cli doctor
```

`--startups` accepts JSON files, individual deck files, and directories of decks.

---

## How scoring works

Eight independent scorers, 100 points total. Each returns a score, a plain-English
rationale and its supporting evidence.

| Component | Points | What it measures |
|---|---:|---|
| **Stage Fit** | 15 | Ordinal distance between the round and the mandate's stages |
| **Sector Fit** | 20 | Primary sector (55%), subsector (25%), thematic keyword overlap (20%) |
| **Geography Fit** | 10 | Headquarters (70%) and target market (30%) against the mandate |
| **Check Size Fit** | 15 | Whether the likely cheque fits the round, the remaining allocation, and the company's minimum investment |
| **Ownership Fit** | 10 | Achievable ownership at the implied post-money vs. the target |
| **Return Potential** | 10 | Exit evidence vs. the exit needed for the target multiple after dilution |
| **Strategic Alignment** | 10 | Share of the investor's stated strategic interests evidenced in the source material |
| **Portfolio Fit** | 10 | Closest holding relationship, plus a diversification bonus |

Two rules run through all of them:

- **Missing data never penalises the startup.** When the inputs a component needs
  are absent, it is awarded 60% of its points (configurable), flagged with an
  asterisk on the report, and the gap is pushed into *confidence* instead.
- **Every score is explained.** No component returns a number without a sentence
  saying how it got there.

---

## Hard constraints

The weighted score answers "how good is the fit?". It cannot answer "is this
investable at all?" — so that is computed separately.

Each mandate dimension carries a **constraint level**:

| Level | Effect |
|---|---|
| `Preference` | Moves the score only |
| `Strong preference` | Moves the score only |
| `Requirement` | Can force `REVIEW` or `FAIL` |
| `Exclusion` | Always `FAIL` |

The **Thesis Constraint Status** is `PASS`, `REVIEW` or `FAIL`. A `FAIL` caps the
headline score (default 45/100) and forces `DO NOT INTRODUCE`, so a deal that
violates the mandate can never present as an 88/100. A `REVIEW` caps it at 72.

Typical `FAIL` conditions:

- explicit sector, geography, stage or business-model exclusion
- a mandatory dimension the company sits outside of
- the whole round smaller than the investor's minimum cheque, or the company's
  minimum investment above the investor's maximum cheque
- a direct competitive conflict with a portfolio company, or a match against a
  named competitive-conflict restriction
- revenue below a required floor
- the investor has **declined** consent

Every failed constraint is explained, with the mandate clause and the deck
evidence that triggered it.

### The thesis-core gate

A `Preference`-level sector cannot fail a constraint, so on its own an off-sector
deck with clean deal mechanics could still total 60-70 and read as `INTRODUCE`
while the analysis lists the sector and return gaps as material mismatches. The
gate stops the headline from contradicting the findings:

| Finding (on real data, not a neutral award) | Effect |
|---|---|
| Sector below 20% of its points, **or** both sector and return potential below 50% of their points (the core is held to a stricter line than the 35% used elsewhere) | Score capped at 45, `DO NOT INTRODUCE` |
| Sector **or** return potential alone below 50% of its points | Score capped at 64, `REVIEW FURTHER` at best |

The rationale names the mismatched components and states the raw score before
the cap. Missing data never trips the gate; it lowers confidence instead. All
thresholds are in `RecommendationBands` (`material_mismatch_ratio`, `core_mismatch_ratio`,
`core_dimensions`, `off_thesis_sector_ratio`, `off_thesis_score_cap`,
`core_mismatch_score_cap`).

---

## Confidence

**Analysis Confidence (0–100%)** is a statement about the *inputs*, never about
the company. It is a weighted completeness measure across five domains:

| Domain | Weight |
|---|---:|
| Investor mandate | 25% |
| Startup core data | 25% |
| Financial metrics | 20% |
| Portfolio data | 15% |
| Investment terms | 15% |

Each component that had to be scored neutrally reduces confidence by a further
5%. Low confidence means *"go and collect more information"*, not *"this is a
bad company"* — the two readings are deliberately kept apart.

---

## The report structure template

Every report the app generates is an instance of one document structure. That
structure is defined once, in
[`reports/templates/one_page_report_template.json`](investment_thesis_matcher/reports/templates/one_page_report_template.json)
— 11 sections and 44 fields, each with its placeholder, its data binding and its
length limit, and no company-, investor- or deal-specific content anywhere in it.

Emit the blank template document and its field inventory:

```bash
python -m investment_thesis_matcher.cli template            # blank PDF + section map
python -m investment_thesis_matcher.cli template --fields   # plus every field binding
```

```
11 sections, 44 fields

#  Section                     Region        Heading
1  header                      full_width    -  (6 fields)
2  match_summary               full_width    -  (4 fields)
3  scorecard                   left_column   SCORECARD  (8 fields)
4  why_it_fits                 left_column   WHY IT FITS  (2 fields)
5  key_concerns                left_column   KEY CONCERNS  (3 fields)
6  opportunity_snapshot        right_column  OPPORTUNITY SNAPSHOT  (6 fields)
7  portfolio_impact            right_column  PORTFOLIO IMPACT  (3 fields)
8  likely_investor_objections  right_column  LIKELY INVESTOR OBJECTIONS  (3 fields)
9  diligence_priorities        right_column  DILIGENCE PRIORITIES  (3 fields)
10 recommended_next_action     full_width    RECOMMENDED NEXT ACTION  (3 fields)
11 footer                      full_width    -  (3 fields)
```

The blank document is rendered by the production `OnePageReport` with only its
**content** seams overridden — geometry, typography, section order, wrapping and
the one-page budget are inherited unchanged. There is no second renderer, so the
template cannot drift away from what the app actually produces; a test asserts
that the section headings and their order are identical in both.

Each field declares:

| Attribute | Meaning |
|---|---|
| `placeholder` | The token shown in the blank document, e.g. `{{FIT_SCORE}}` |
| `source` | The `MatchResult` attribute that fills it at render time |
| `type` | `text`, `score`, `enum`, `percent`, `paragraph`, `bullets`, `static_text`, `image` |
| `allowed_values` | The closed vocabulary, where one applies (status, recommendation, overlap type, severity, conflict risk, consent status) |
| `max_items` / `max_lines` / `max_chars` | The truncation budget that keeps the page to one page |
| `empty_text` | What renders when there is no data — never a fabricated value |
| `rendered_in_pdf` | `false` for fields carried only in the JSON record (an objection's `tied_to`, a diligence item's `why_it_matters`) |

The template is also a live contract, not documentation that rots. Tests assert
that its scorecard rows match `SCORER_ORDER` and its points match
`ScoringWeights`; that its `allowed_values` match the `ConstraintStatus`,
`Recommendation`, `OverlapType` and severity enums; that its page geometry
matches `PDFLayout`; that its footer statement matches `config.pdf_footer`; and
that no monetary amount, percentage or example company name has leaked into it.
Change a weight or add a recommendation value and the template tests fail until
the structure is updated with it.

To restructure the report — reorder sections, retitle a heading, change a bullet
cap, add a field — edit the JSON. The blank document follows immediately;
`pdf_generator.py` changes only if a genuinely new *kind* of block is needed.

Both artefacts are checked in:
[`investment_thesis_match_TEMPLATE.pdf`](investment_thesis_matcher/examples/sample_output/investment_thesis_match_TEMPLATE.pdf)
alongside the filled sample reports.

---

## The Claude API integration

The app calls the Claude API for the two jobs a rule engine is genuinely bad at.
It does **not** hand over the scoring.

| Stage | Who does it | Why |
|---|---|---|
| Reading the deck | **Claude** (`llm/extraction.py`) | Slide layouts are arbitrary; regex rules are brittle |
| Scoring, constraints, confidence | **Deterministic engine** | Must be auditable, reproducible and explainable |
| Writing the analysis | **Claude** (`llm/narrative.py`) | Prose is the job an LLM is actually good at |

That split is deliberate. If Claude scored the deal you would have a number
nobody can reproduce or defend; if the rules wrote the deck reader you would
have the field coverage measured below. Each side does what it is good at.

### What it is worth

Measured on a real 30-slide investor deck:

| | Rule parser only | With Claude |
|---|---:|---:|
| Fields populated | 20 | **36** |
| Fields with a verified citation | — | **33** |
| Analysis confidence | 56% | **83%** |
| Cost per analysis | $0 | **~$0.28-0.34** |
| Wall-clock | ~2s | ~95-115s |

### Setup

```bash
cp .env.example .env
# put your key from console.anthropic.com in ANTHROPIC_API_KEY
python -m investment_thesis_matcher.cli doctor
```

```
Claude API: claude-opus-5-5 at high effort, key sk-ant-api0...PAAA - deck extraction, written analysis

OK - claude-opus-5-5 responded in 2.0s using key sk-ant-api0...PAAA.
```

Locally `.env` overrides the machine environment, so a stale `ANTHROPIC_API_KEY`
exported in a shell profile cannot silently shadow the project's key. In
production there is no `.env` and the platform's variables are used as-is.

### How hallucination is prevented

Every field Claude returns is verified against the deck before it is accepted:

1. the field key must exist in the registry,
2. the cited slide label must be a real slide **in this deck**,
3. the quoted snippet must actually appear **on that slide**,
4. the value must parse as the field's declared type.

Anything that fails is dropped and recorded as a warning on the profile. The
model is asked to cite and quote precisely so this check has something to bite
on — `test_llm.py` proves a fabricated `$99M` raise with an invented quote is
rejected rather than stored.

The written analysis has its own guardrail. The engine decides *what is wrong*;
Claude only decides *how it reads*. Concretely:

- Claude is given the scores as settled inputs, and its output schema has no
  field for a score, a status or a recommendation.
- The number of key concerns is capped at the number of misalignments the engine
  found — if the engine found two, a third bullet from the model is discarded.
- Concern severities stay engine-owned.
- Objections derived from a failed constraint keep the engine's wording.
- The "raw score was capped because a constraint is unmet" sentence is
  re-appended if the rewrite drops it.

### Controls

Sidebar toggles, CLI flags and environment variables all reach the same settings:

```bash
python -m investment_thesis_matcher.cli match --investor a.json --startup deck.pdf
python -m investment_thesis_matcher.cli match ... --no-llm          # engine only
python -m investment_thesis_matcher.cli match ... --effort medium   # ~2x faster
python -m investment_thesis_matcher.cli match ... --model claude-sonnet-5-5
```

Every run reports which path it took, and the JSON record carries an
`_analysis_provenance` block naming the reader, the writer and the model.

### When the API is unavailable

No key, a rate limit, a network failure or a refusal all degrade the same way:
the run continues on the rule parser and the rule-written text, and the report
says so. An analysis is never blocked by the API being down.

---

## Email notifications

Every completed analysis is emailed to the TEN Capital inbox through
[Resend](https://resend.com), with the one-page PDF and the structured JSON
record attached. The email mirrors the report's section order, so the inbox and
the document read the same way.

```
[TEN Capital] AccuBreath × Meridian Health Ventures — 72/100 · REVIEW
  attachments: AccuBreath__Meridian_Health_Ventures__thesis_match.pdf
               AccuBreath__Meridian_Health_Ventures__thesis_match.json
```

The body carries the four headline tiles, the scorecard, why it fits, key
concerns, the opportunity snapshot, portfolio impact, likely objections,
diligence priorities, the recommended next action, and a **How this analysis was
produced** block naming who read the deck, who wrote the prose and which model
ran. Every message has a plain-text alternative.

### Setup

```bash
# in .env
RESEND_API_KEY=re_...
ITM_EMAIL_FROM=TEN Capital Matcher <matcher@tencapital.group>
ITM_EMAIL_TO=Info@tencapital.group
```

Verify both integrations and deliver a real test message:

```bash
python -m investment_thesis_matcher.cli doctor --send-test
```

```
Claude API: claude-opus-5-5 at high effort, key sk-ant-api0...PAAA - deck extraction, written analysis
  OK - claude-opus-5-5 responded in 2.4s using key sk-ant-api0...PAAA.

Email: TEN Capital Matcher <matcher@tencapital.group> -> Info@tencapital.group (key re_WWj...5hag, attaching PDF + JSON)
  domain tencapital.group: verified / sending enabled
  OK - sender domain 'tencapital.group' is verified.
  Emailed Info@tencapital.group (id 3abcca25-...).
```

`doctor` checks the sender domain explicitly, because an unverified `from`
domain is the single most common reason Resend rejects a send — and it fails at
delivery time, not at configuration time.

### Controls

| Setting | Effect |
|---|---|
| `ITM_EMAIL_ENABLED` | Master switch |
| `ITM_EMAIL_TO` / `_CC` / `_BCC` / `_REPLY_TO` | Recipients, comma separated |
| `ITM_EMAIL_ATTACH_PDF` / `_JSON` | Which files to attach |
| `ITM_EMAIL_PER_COMPANY` | In a batch, also send one email per company |
| `ITM_EMAIL_ONLY_ACTIONABLE` | Skip `DO NOT INTRODUCE` results |

```bash
python -m investment_thesis_matcher.cli match ... --no-email
python -m investment_thesis_matcher.cli match ... --email-to partner@example.com
```

The Streamlit sidebar has the same toggles, a recipients field and a **Send test
email** button; the PDF tab has **Email this report now** for a manual send.

Batch runs send one ranking summary (with the top match's PDF attached) rather
than flooding the inbox — turn on `ITM_EMAIL_PER_COMPANY` if you want both.

### Failure behaviour

Email is the last step and can never break an analysis. A missing key, an
unverified domain, a rate limit or a network failure is caught, reported in the
run report and logged; the PDF and JSON are still produced. Client errors are
not retried (they will not succeed on a second attempt); rate limits are, with
backoff. Attachments over 15 MB are dropped and the message is sent without
them rather than failing outright.

When the analysis itself ran on a degraded path — Claude unavailable, so the
rule parser read the deck — the email says so in a highlighted note at the top,
so nobody mistakes a fallback run for a full one.

---

## Deploying to Railway

The repo is Railway-ready: `railway.json` and `Procfile` define the build and
start command, `.streamlit/config.toml` carries the runtime settings, and
`.python-version` pins the interpreter.

### 1. Create the service

```bash
npm i -g @railway/cli
railway login
railway init
railway up
```

Or point Railway at the GitHub repo — it detects Nixpacks, installs
`requirements.txt` and uses the start command from `railway.json`.

### 2. Set the service variables

In **Railway → your service → Variables**. Never put the key in the repo:

| Variable | Value |
|---|---|
| `ANTHROPIC_API_KEY` | your key from console.anthropic.com |
| `ITM_LLM_MODEL` | `claude-opus-5-5` |
| `ITM_LLM_EFFORT` | `high`, or `medium` for faster/cheaper runs |
| `ITM_DATABASE_PATH` | `/data/ten_capital_matches.sqlite3` (see step 3) |
| `RESEND_API_KEY` | your key from resend.com/api-keys |
| `ITM_EMAIL_FROM` | a sender on a **verified** Resend domain |
| `ITM_EMAIL_TO` | `Info@tencapital.group` |
| `ITM_LOG_LEVEL` | `INFO` |

`PORT` is injected by Railway; the start command already binds to it and to
`0.0.0.0`.

### 3. Attach a volume if you want the database to persist

Railway filesystems are ephemeral — without a volume the SQLite match history is
wiped on every deploy. **Railway → service → Volumes → New Volume**, mount path
`/data`, then set `ITM_DATABASE_PATH=/data/ten_capital_matches.sqlite3`.

Generated PDFs and JSON need no volume: the UI streams downloads from memory.

### A note on the entry point

`app.py` puts the repo root on `sys.path` before importing its own package.
That is not incidental: Streamlit's script runner adds the *script's* directory
to `sys.path`, never the working directory, so
`streamlit run investment_thesis_matcher/app.py` cannot import the package that
contains it without help. The bootstrap is self-locating, so the app starts the
same way under `streamlit run`, `python -m streamlit run`, and from any working
directory. `test_deployment.py` reproduces that exact launch condition.

### 4. Health and timeouts

Railway health-checks `/_stcore/health`, which Streamlit serves. Note that a
full Claude analysis takes 90-120 seconds at `high` effort; that is a
long-running request inside an established WebSocket session, not an HTTP
request, so Railway's proxy timeout does not apply. If you want faster page
interactions, set `ITM_LLM_EFFORT=medium`.

### 5. Verify the deployment

```bash
railway run python -m investment_thesis_matcher.cli doctor
```

This runs the key/model/connectivity check inside the deployed environment.

### Cost control in production

Each full analysis is roughly $0.22-0.27 at `claude-opus-5-5` / `high`. The system
prompts sit behind a cache breakpoint, so repeat runs in the same window bill
the prefix at about a tenth of the input rate — the measured second run cost
$0.279 against $0.336 for the first. To cut spend further: `ITM_LLM_EFFORT=medium`,
`ITM_LLM_MODEL=claude-sonnet-5-5`, or `ITM_LLM_EXTRACTION=false` to keep the
written analysis but read decks with the rules.

---

## Data provenance

Every startup field is stored as a `DataPoint` carrying `value`, `source`,
`confidence` and `provenance`:

| Provenance | Meaning |
|---|---|
| `Extracted` | Read from an uploaded deck; `source` is the slide or page |
| `Provided` | Typed in by a user or supplied in a JSON profile |
| `Calculated` | Derived arithmetically (e.g. annualised MRR) |
| `Inferred` | An analytical inference (e.g. sector classification), always at lower confidence |
| `Missing` | Not available anywhere — never defaulted, never invented |

```json
{
  "annual_revenue": {
    "value": 2500000,
    "source": "Slide 11",
    "confidence": 0.95,
    "provenance": "Extracted"
  }
}
```

A deliberate guard sits in the deck parser: a number is only accepted as money
when the surrounding text carries a currency symbol or a magnitude word. A
financial table reading `Revenue - 2,430 10,620 69,890` leaves `revenue`
`Missing` rather than importing `$2,430`.

The full provenance table is visible in the Streamlit **Startups** tab and is
embedded in every JSON record.

---

## Consent and data handling

Consent is captured, never inferred:

- `Explicit` / `Implied` / `Unknown` / `Declined`
- separate permissions for storing the profile, matching, and contact
- consent timestamp and the data source that produced the profile

If consent has not been captured, the record stores `consent_status = "Unknown"`.
If the investor has **declined**, the matcher raises a hard constraint failure
and the report says so — the profile must not be used for outreach.

---

## Inputs

### Investor profile

JSON (see [`examples/investor_profile.json`](investment_thesis_matcher/examples/investor_profile.json)),
CSV (one investor per row, flat column names), the Streamlit form, or the
`InvestorProfile` model directly.

Captured: identity and contact; mandate (stages, sectors, subsectors,
geographies, cheque range and typical cheque, target ownership, lead
willingness, follow-on capacity, business models, minimum traction, minimum
revenue, target maturity); return profile (multiple, IRR, horizon, exit
expectations and pathways, risk tolerance); ten categories of strategic
interest; nine categories of exclusion; the portfolio; and the consent record.

### Startup

- **Pitch deck** — `.pdf` (PyMuPDF, falling back to pdfplumber) or `.pptx`
  (python-pptx, including tables, grouped shapes and speaker notes).
- **Executive summary** — `.docx` (python-docx). Word files have no pages to
  cite, so the parser reconstructs *sections* — cut at real heading styles, or
  at the short bold paragraphs documents actually use — and cites those.
  Legacy `.ppt` and `.doc` are rejected with instructions rather than parsed badly.
- **JSON** — a flat mapping of field keys to values, or the fully serialised form.
- **Manual entry** — any field, in the Streamlit UI.

Around 55 fields are modelled across Company, Fundraise, Commercial, Market,
Team, Technology and Exit. Page and slide references are preserved throughout.

---

## Outputs

### One-page PDF

Titled **INVESTMENT THESIS MATCH**, containing: header (investor, firm, startup,
date, mandate summary); the four headline tiles (fit score, constraint status,
recommendation, confidence); the eight-row scorecard with bars and totals;
opportunity snapshot; why it fits; key concerns; portfolio impact; the top three
likely objections; the top three diligence priorities; the recommended next
action; and the footer
`TEN Capital — Confidential — For Authorized Recipients Only`.

The single-page guarantee is structural, not incidental: every block has a fixed
vertical budget, every string is measured with `pdfmetrics.stringWidth` and
truncated to fit, and blocks that will not fit are dropped before being drawn.
Tests assert one page for a strong fit, for every failing example, and for a
profile containing nothing but a company name.

### Structured JSON record

`record_type: "investor_thesis_match"`, emitting the TEN Capital schema keys
verbatim (`investor`, `startup`, `mandate`, `fit`, `portfolio_analysis`,
`likely_objections`, `diligence_priorities`, `recommended_action`, `interests`,
`activity_timestamp`, `consent_status`) plus additive `explanation` and
`provenance` blocks holding every rationale, constraint finding, confidence
breakdown and field-level source.

Batch runs also emit a ranked `investor_thesis_match_batch` document.

### SQLite store

`storage/database.py` persists investors, startups and match records with upsert
semantics and query helpers. Point `ITM_DATABASE_PATH` at a shared file, or swap
the module for Postgres behind the same four public methods.

---

## Tuning the model

Nothing analytical is hard-coded in the application layer. `config.py` holds
scoring weights, thresholds, recommendation bands, confidence weights, PDF
geometry and brand colours, all overridable at runtime:

```bash
export ITM_CONFIG_FILE=./config.local.yaml
```

```yaml
# config.local.yaml — a sector-led thesis with a tighter introduction bar
weights:
  sector: 30.0
  stage: 10.0
  strategic: 15.0
  geography: 5.0
bands:
  high_priority: 85.0
  introduce: 70.0
  fail_score_cap: 40.0
thresholds:
  neutral_award_ratio: 0.5
  check_round_share_ceiling: 0.5
layout:
  max_bullets: 3
```

Or in code:

```python
from investment_thesis_matcher.config import AppConfig
from investment_thesis_matcher.analysis.thesis_matcher import ThesisMatcher

config = AppConfig().with_overrides({"weights": {"sector": 30.0, "stage": 10.0}})
result = ThesisMatcher(config).match(investor, startup)
```

Weights need not total 100 — `max_score` follows the configured total and the
report scales with it.

The taxonomies (stages, sectors and their adjacency graph, geography hierarchy,
business models) live in `utils/normalization.py` as plain data: adding a synonym
is a one-line edit that requires no change to the scoring logic. The deck
extraction rules in `parsers/deck_parser.py` are a declarative list of
`ExtractionRule` objects — adding a field means adding a registry entry and a
rule, not editing a parser.

---

## Architecture

```text
investment_thesis_matcher/
│
├── app.py                     # Streamlit router: analyzer <-> console
│
├── ui/
│   ├── theme.py               # TEN Capital design system (all Streamlit CSS)
│   ├── analyze.py             # the branded one-click front door
│   └── console.py             # the seven-tab workbench
│
├── static/                    # public dir: favicons, manifest, brand mark
├── assets/                    # PDF footer logo
├── cli.py                     # doctor / match / batch / investors / template / demo
├── pipeline.py                # end-to-end orchestration, incl. LLM stages
├── config.py                  # weights, thresholds, bands, layout, colours
├── loaders.py                 # JSON, CSV and flat-form input loaders
│
├── llm/
│   ├── client.py              # Anthropic client, retries, errors, token accounting
│   ├── config.py              # key, model, effort, per-stage toggles
│   ├── extraction.py          # deck -> cited fields, verified against the slides
│   ├── narrative.py           # report prose over the engine's scores
│   ├── prompts.py             # cacheable system prompts
│   └── schemas.py             # structured-output schemas
│
├── notifications/
│   ├── client.py              # Resend REST transport, retries, error mapping
│   ├── config.py              # key, sender, recipients, attachment toggles
│   ├── templates.py           # table-based HTML + plain-text rendering
│   └── sender.py              # builds attachments and sends
│
├── parsers/
│   ├── pdf_parser.py          # PyMuPDF with a pdfplumber fallback
│   ├── pptx_parser.py         # python-pptx, incl. tables and notes
│   ├── docx_parser.py         # python-docx, sectioned for citable references
│   └── deck_parser.py         # declarative extraction rules -> StartupProfile
│
├── models/
│   ├── investor.py            # identity, mandate, returns, exclusions, portfolio, consent
│   ├── startup.py             # DataPoint provenance model + field registry
│   └── match_result.py        # scores, constraints, objections, diligence
│
├── analysis/
│   ├── thesis_matcher.py      # the engine: constraints, confidence, recommendation
│   ├── scoring.py             # the eight component scorers
│   ├── portfolio_analysis.py  # overlap classification and diversification
│   ├── objections.py          # likely investor objections
│   └── diligence.py           # diligence priorities
│
├── reports/
│   ├── pdf_generator.py       # the one-page report
│   ├── template.py            # loads the structure template, renders it blank
│   ├── templates/             # one_page_report_template.json - the document contract
│   └── json_export.py         # TEN Capital record + batch export
│
├── storage/database.py        # SQLite persistence
├── utils/
│   ├── normalization.py       # money, stages, sectors, geographies, models
│   └── validation.py          # advisory validation of every input
├── examples/                  # investor, startup, batch and sample output
└── tests/                     # 375 unit and integration tests

tools/build_brand_assets.py    # regenerates the favicon set and brand mark
```

The engine takes model objects in and returns model objects out. It has no
knowledge of Streamlit, the CLI or the renderers — which is exactly what lets
`match_many_investors()` (one startup, many investors) reuse it unchanged.

---

## Testing

```bash
python -m pytest investment_thesis_matcher/tests -q          # all 375
python -m pytest investment_thesis_matcher/tests -q -k pdf   # a subset
```

Coverage includes: money/stage/sector/geography normalisation and the
regressions behind them; model validation and provenance; each of the eight
scorers including their neutral-award paths; hard-constraint failures for
sector, geography, stage, competitive conflict, revenue floor and declined
consent; the score cap on a violation; portfolio overlap classification;
objection and diligence generation; deck parsing from synthetically generated
PDF **and** PPTX decks (no binary fixtures); the one-page PDF guarantee across
best, worst and empty cases; the JSON schema; SQLite round-tripping; the
report structure template's completeness, genericity and agreement with the
engine's enums, weights and layout; the Claude extraction verifier and narrative
guardrails against a fake client; and the Resend payload, rendering, escaping
and failure handling against a fake transport.

The suite is hermetic by construction: an autouse fixture strips both API keys,
so no test can call Claude, send an email, spend money or need a network.

---

## Extending

**Add a startup field.** Add a `FieldSpec` to `FIELD_REGISTRY` in
`models/startup.py`, then an `ExtractionRule` in `parsers/deck_parser.py`.
It becomes visible in the UI, the provenance table and the JSON record with no
further changes.

**Add a scoring dimension.** Add a weight to `ScoringWeights`, a label to
`COMPONENT_LABELS`, a scorer to `analysis/scoring.py`, and its key to
`SCORER_ORDER`. The report renders whatever components it is given.

**Add an objection or diligence rule.** Append a rule in `analysis/objections.py`
or `analysis/diligence.py`. Both de-duplicate and rank by priority.

**Run the reverse workflow.** `ThesisMatcher.match_many_investors(startup,
investors)` returns results ranked by outreach priority, each with a
`likelihood_of_interest` and a likely objection. The CLI exposes it as
`cli investors`.

---

## Limitations

Stated plainly, because they matter to how the output should be read:

- **The scorer is deterministic and rule-based**, not a language model — by
  design, so every number is reproducible and defensible. Claude reads the deck
  and writes the prose; it never sets a score. That means the scoring still
  matches vocabulary, taxonomies and arithmetic rather than understanding a
  novel business model the way a partner would.
- **The LLM stages cost money and time.** Roughly $0.22-0.27 and 90-120 seconds
  per full analysis at `claude-opus-5-5` / `high`. Both are tunable; neither is
  required for the app to work.
- **Extraction verification is necessary, not sufficient.** It proves a value was
  printed on the cited slide. It cannot prove the deck's claim is true.
- **Image-only decks yield nothing.** There is no OCR, and Claude is sent the
  extracted text rather than the page images. A scanned deck produces an explicit
  warning and an empty profile to complete by hand.
- **Currency is not converted.** Amounts are parsed as numbers and compared
  directly; a mandate in USD against a round in EUR compares the raw figures.
  Convert before import if that matters.
- **Return potential uses a documented proxy** when no comparable exit value is
  given (SOM × 2.5, or 10% of SAM × 2.5, with an assumed 55% of ownership
  surviving to exit). Those constants are configurable and every use of them is
  labelled as an inference in the output.
- **Portfolio conflict detection is textual.** It compares descriptions and
  taxonomies; it cannot know that two differently-worded products compete. The
  report therefore asks the analyst to confirm scope rather than asserting it.
- **Confidence measures input completeness, not truthfulness.** Nothing here
  verifies that a deck's claims are true.

---

**TEN Capital — Confidential — For Authorized Recipients Only**
