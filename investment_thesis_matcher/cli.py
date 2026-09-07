"""Command-line interface.

    python -m investment_thesis_matcher.cli match --investor a.json --startup b.pdf
    python -m investment_thesis_matcher.cli batch --investor a.json --startups decks/
    python -m investment_thesis_matcher.cli investors --startup b.json --investors i1.json i2.json
    python -m investment_thesis_matcher.cli demo

Every command writes a one-page PDF and a structured JSON record, and prints a
short summary to stdout.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from .analysis.thesis_matcher import ThesisMatcher
from .config import CONFIG, configure_logging
from .loaders import (
    load_example_batch,
    load_example_investor,
    load_example_investors,
    load_example_startup,
    load_investor_json,
    load_startups_json,
)
from .llm.client import get_client
from .llm.config import LLMSettings, load_llm_settings
from .notifications.client import ResendClient
from .notifications.config import EmailSettings, load_email_settings
from .notifications.sender import send_test_email
from .models.investor import InvestorProfile
from .models.match_result import MatchResult
from .models.startup import StartupProfile
from .pipeline import analyze, analyze_investors, analyze_many, load_startup
from .reports.json_export import export_batch, export_json
from .reports.pdf_generator import generate_pdf_report
from .reports.template import (
    TEMPLATE_PATH,
    load_template,
    render_template_pdf,
    template_fields,
)
from .storage.database import MatchDatabase
from .utils.validation import validate_investor, validate_startup

logger = logging.getLogger(__name__)

DECK_SUFFIXES = {".pdf", ".pptx", ".ppt", ".docx", ".doc"}


def _collect_sources(paths: Sequence[str]) -> List:
    """Expand CLI arguments into deck paths and pre-built profiles.

    Deck paths are returned unresolved so the pipeline can decide whether Claude
    or the rule parser reads them.
    """
    sources: List = []
    for raw in paths:
        target = Path(raw)
        if target.is_dir():
            sources.extend(
                child
                for child in sorted(target.iterdir())
                if child.suffix.lower() in DECK_SUFFIXES
            )
            continue
        if target.suffix.lower() == ".json":
            sources.extend(load_startups_json(target))
            continue
        sources.append(target)
    return sources


def _print_warnings(label: str, report) -> None:
    for error in report.errors:
        print(f"  [error]   {label}: {error}")
    for warning in report.warnings:
        print(f"  [warning] {label}: {warning}")


def _emit(
    result: MatchResult,
    investor: InvestorProfile,
    startup: StartupProfile,
    output_dir: Path,
    save_db: bool,
) -> None:
    pdf_path = generate_pdf_report(result, output_dir / _stem(result, "pdf"))
    json_path = export_json(result, output_dir / _stem(result, "json"), investor, startup)
    print(f"\n{result.startup_name} -> {result.investor_firm or result.investor_name}")
    print(f"  Fit score      : {result.score_display}")
    print(f"  Constraints    : {result.constraint_status.value}")
    print(f"  Confidence     : {result.confidence_display}")
    print(f"  Recommendation : {result.recommendation.value}")
    print(f"  PDF            : {pdf_path}")
    print(f"  JSON           : {json_path}")
    if save_db:
        database = MatchDatabase()
        match_id = database.save_match(result, investor, startup)
        print(f"  Stored as match id {match_id} in {database.path}")


def _stem(result: MatchResult, suffix: str) -> str:
    def safe(value: str) -> str:
        return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in value).strip("_")

    return f"{safe(result.startup_name)}__{safe(result.investor_firm or result.investor_name)}.{suffix}"


def _llm_settings(args: argparse.Namespace) -> LLMSettings:
    """Apply --no-llm / --effort / --model overrides to the env settings."""
    settings = load_llm_settings()
    if getattr(args, "no_llm", False):
        settings = settings.with_overrides(enabled=False)
    return settings.with_overrides(
        effort=getattr(args, "effort", None), model=getattr(args, "model", None)
    )


def _email_settings(args: argparse.Namespace) -> EmailSettings:
    """Apply --no-email / --email-to overrides to the env settings."""
    settings = load_email_settings()
    if getattr(args, "no_email", False):
        settings = settings.with_overrides(enabled=False)
    recipients = getattr(args, "email_to", None)
    if recipients:
        settings = settings.with_overrides(
            to=[part.strip() for part in recipients.split(",") if part.strip()]
        )
    return settings


def cmd_match(args: argparse.Namespace) -> int:
    investor = load_investor_json(args.investor)
    settings = _llm_settings(args)
    print(f"Investor: {investor.name} ({investor.firm})")
    _print_warnings("investor", validate_investor(investor))
    print(settings.status_line())

    email_settings = _email_settings(args)
    print(email_settings.status_line())

    result, startup, report = analyze(
        investor, args.startup, CONFIG, settings, email_settings
    )

    print(f"Startup : {startup.company_name} "
          f"({len(startup.present_fields())} fields populated)")
    _print_warnings("startup", validate_startup(startup))
    for line in report.lines():
        print(f"  {line}")
    _print_usage(report)

    _emit(result, investor, startup, Path(args.output), args.save)
    return 0


def _print_usage(report) -> None:
    """Report token spend from the run itself, not from a freshly built client."""
    usage = report.usage or {}
    if not usage.get("calls"):
        return
    print(
        f"  {usage['calls']} Claude call(s) on {usage['model']}: "
        f"{usage['input_tokens']:,} in / {usage['output_tokens']:,} out"
        + (f", {usage['cache_read_tokens']:,} cached" if usage.get("cache_read_tokens") else "")
        + f", {usage['seconds']:.1f}s, ~${usage['estimated_cost_usd']:.3f}"
    )


def cmd_batch(args: argparse.Namespace) -> int:
    investor = load_investor_json(args.investor)
    settings = _llm_settings(args)
    print(settings.status_line())

    sources = _collect_sources(args.startups)
    if not sources:
        print("No startups found.", file=sys.stderr)
        return 1

    email_settings = _email_settings(args)
    print(email_settings.status_line())
    results, startups, report = analyze_many(
        investor, sources, CONFIG, settings, email_settings
    )
    for line in report.lines():
        print(f"  {line}")
    _print_usage(report)
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"\nRanked matches for {investor.firm} ({len(results)} companies)\n")
    header = (
        f"{'#':<3}{'Company':<26}{'Score':>6}  {'Status':<7}{'Conf':>5}  "
        f"{'Recommended action':<26}{'Major concern'}"
    )
    print(header)
    print("-" * len(header))
    for index, result in enumerate(results, start=1):
        row = result.summary_row()
        print(
            f"{index:<3}{row['company'][:25]:<26}{row['fit_score']:>6.1f}  "
            f"{row['constraint_status']:<7}{row['confidence']:>4.0f}%  "
            f"{row['recommended_action']:<26}{row['major_concern'][:40]}"
        )

    batch_path = export_batch(results, output_dir / "batch_results.json", investor)
    print(f"\nBatch record: {batch_path}")

    by_name = {profile.company_name: profile for profile in startups}
    for result in results:
        if args.all_pdfs or result is results[0]:
            generate_pdf_report(result, output_dir / _stem(result, "pdf"))
    print(
        "PDF written for the top match"
        if not args.all_pdfs
        else f"PDFs written for all {len(results)} matches"
    )
    if args.save:
        database = MatchDatabase()
        for result in results:
            database.save_match(result, investor, by_name.get(result.startup_name))
        print(f"Stored {len(results)} matches in {database.path}")
    return 0


def cmd_investors(args: argparse.Namespace) -> int:
    """Reverse workflow: one startup against many investors."""
    settings = _llm_settings(args)
    print(settings.status_line())
    startup = load_startup(args.startup)
    investors = [load_investor_json(path) for path in args.investors]
    results, report = analyze_investors(
        startup, investors, CONFIG, settings, _email_settings(args)
    )
    for line in report.lines():
        print(f"  {line}")
    _print_usage(report)

    print(f"\nInvestor ranking for {startup.company_name}\n")
    header = (
        f"{'#':<3}{'Investor':<26}{'Score':>6}  {'Status':<7}"
        f"{'Interest':<14}{'Outreach priority':<26}{'Likely objection'}"
    )
    print(header)
    print("-" * len(header))
    for index, result in enumerate(results, start=1):
        row = result.investor_row()
        print(
            f"{index:<3}{(row['firm'] or row['investor'])[:25]:<26}{row['fit_score']:>6.1f}  "
            f"{row['constraint_status']:<7}{row['likelihood_of_interest']:<14}"
            f"{row['outreach_priority']:<26}{row['likely_objection'][:34]}"
        )

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    export_batch(results, output_dir / "investor_ranking.json")
    print(f"\nRanking record: {output_dir / 'investor_ranking.json'}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    """Run the bundled example end-to-end and write the sample outputs."""
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    investor = load_example_investor()
    startup = load_example_startup()
    matcher = ThesisMatcher(CONFIG)

    result = matcher.match(investor, startup)
    _emit(result, investor, startup, output_dir, args.save)

    batch = matcher.match_many_startups(investor, load_example_batch())
    export_batch(batch, output_dir / "sample_batch_results.json", investor)
    print("\nMulti-company ranking:")
    for index, item in enumerate(batch, start=1):
        row = item.summary_row()
        print(
            f"  {index}. {row['company']:<26} {row['fit_score']:>5.1f}  "
            f"{row['constraint_status']:<7} {row['recommended_action']}"
        )

    reverse = matcher.match_many_investors(startup, load_example_investors())
    print("\nReverse workflow (one startup -> many investors):")
    for index, item in enumerate(reverse, start=1):
        row = item.investor_row()
        print(
            f"  {index}. {row['firm']:<32} {row['fit_score']:>5.1f}  "
            f"{row['likelihood_of_interest']:<14} {row['outreach_priority']}"
        )
    return 0


def cmd_template(args: argparse.Namespace) -> int:
    """Emit the blank report structure template (PDF, and optionally the spec)."""
    template = load_template()
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    pdf_path = render_template_pdf(
        output_dir / "investment_thesis_match_TEMPLATE.pdf", CONFIG, template
    )
    print(f"Template: {template['template_id']} v{template['template_version']}")
    print(f"  Definition : {TEMPLATE_PATH}")
    print(f"  Blank PDF  : {pdf_path}")

    rows = template_fields(template)
    print(f"\n{len(template['sections'])} sections, {len(rows)} fields\n")
    header = f"{'#':<3}{'Section':<28}{'Region':<14}{'Heading'}"
    print(header)
    print("-" * len(header))
    for entry in template["sections"]:
        count = sum(1 for row in rows if row["section"] == entry["id"])
        print(
            f"{entry['order']:<3}{entry['id']:<28}{entry['region']:<14}"
            f"{entry.get('heading') or '-'}  ({count} fields)"
        )

    if args.fields:
        print("\nField inventory:")
        for row in rows:
            marker = "" if row["rendered_in_pdf"] else "  [record only]"
            print(
                f"  {row['section']}.{row['field']:<32} "
                f"{str(row['placeholder'])[:42]:<44} <- {row['source']}{marker}"
            )
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    """Check both integrations: the Claude API and Resend email delivery."""
    failures = 0

    settings = _llm_settings(args)
    print(settings.status_line())
    if not settings.available:
        print(
            "  The app will still run: scoring is deterministic and the rule parser "
            "reads decks. Set ANTHROPIC_API_KEY to enable Claude."
        )
    else:
        check = get_client(settings).health_check()
        if check.get("ok"):
            print(
                f"  OK - {check['model']} responded in {check['latency_seconds']}s "
                f"using key {check['key']}."
            )
        else:
            print(f"  FAILED - {check.get('detail')}", file=sys.stderr)
            failures += 1

    print()
    return _check_email(args, failures)


def _check_email(args: argparse.Namespace, failures: int) -> int:
    """Second half of `doctor`: the Resend configuration and sender domain."""
    email_settings = _email_settings(args)
    print(email_settings.status_line())
    if not email_settings.available:
        print(
            "  Analyses will still run; nothing will be emailed. Set RESEND_API_KEY "
            "and ITM_EMAIL_TO to enable notifications."
        )
        return 1 if failures else 0

    domains = ResendClient(email_settings).verified_domains()
    if not domains.get("ok"):
        print(f"  FAILED - {domains.get('detail')}", file=sys.stderr)
        return 1
    for domain in domains["domains"]:
        print(f"  domain {domain['name']}: {domain['status']} / sending {domain['sending']}")
    if not domains["sender_domain_verified"]:
        print(
            f"  FAILED - the sender domain '{domains['sender_domain']}' is not verified; "
            "Resend will reject these sends.",
            file=sys.stderr,
        )
        return 1
    print(f"  OK - sender domain '{domains['sender_domain']}' is verified.")

    if getattr(args, "send_test", False):
        outcome = send_test_email(email_settings)
        print(f"  {outcome.summary()}")
        if not outcome.sent:
            return 1
    else:
        print("  (pass --send-test to deliver a real test email)")
    return 1 if failures else 0


def _add_llm_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--no-llm",
        action="store_true",
        help="Skip Claude entirely and use the deterministic path only",
    )
    parser.add_argument(
        "--effort",
        choices=["low", "medium", "high", "xhigh", "max"],
        default=None,
        help="Claude reasoning effort (default from ITM_LLM_EFFORT, else high)",
    )
    parser.add_argument("--model", default=None, help="Override ITM_LLM_MODEL")
    parser.add_argument(
        "--no-email",
        action="store_true",
        help="Do not email the results of this run",
    )
    parser.add_argument(
        "--email-to",
        default=None,
        help="Override ITM_EMAIL_TO for this run (comma separated)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="investment-thesis-matcher",
        description="TEN Capital Investment Thesis Matcher",
    )
    parser.add_argument("--log-level", default=None, help="DEBUG, INFO, WARNING, ERROR")
    subparsers = parser.add_subparsers(dest="command", required=True)

    doctor_parser = subparsers.add_parser(
        "doctor", help="Verify the Claude API key, model and connectivity"
    )
    _add_llm_flags(doctor_parser)
    doctor_parser.add_argument(
        "--send-test", action="store_true", help="Deliver a real test email"
    )
    doctor_parser.set_defaults(func=cmd_doctor)

    match_parser = subparsers.add_parser("match", help="Match one investor to one startup")
    match_parser.add_argument("--investor", required=True, help="Investor profile JSON")
    match_parser.add_argument("--startup", required=True, help="Startup JSON, PDF or PPTX")
    match_parser.add_argument("--output", default=str(CONFIG.output_dir))
    match_parser.add_argument("--save", action="store_true", help="Persist to the database")
    _add_llm_flags(match_parser)
    match_parser.set_defaults(func=cmd_match)

    batch_parser = subparsers.add_parser("batch", help="Rank many startups for one investor")
    batch_parser.add_argument("--investor", required=True)
    batch_parser.add_argument("--startups", required=True, nargs="+",
                              help="JSON files, deck files or directories of decks")
    batch_parser.add_argument("--output", default=str(CONFIG.output_dir))
    batch_parser.add_argument("--all-pdfs", action="store_true",
                              help="Write a PDF for every company, not just the top match")
    batch_parser.add_argument("--save", action="store_true")
    _add_llm_flags(batch_parser)
    batch_parser.set_defaults(func=cmd_batch)

    investors_parser = subparsers.add_parser(
        "investors", help="Rank many investors for one startup (reverse workflow)"
    )
    investors_parser.add_argument("--startup", required=True)
    investors_parser.add_argument("--investors", required=True, nargs="+")
    investors_parser.add_argument("--output", default=str(CONFIG.output_dir))
    _add_llm_flags(investors_parser)
    investors_parser.set_defaults(func=cmd_investors)

    template_parser = subparsers.add_parser(
        "template", help="Emit the blank report structure template"
    )
    template_parser.add_argument("--output", default=str(CONFIG.output_dir))
    template_parser.add_argument(
        "--fields", action="store_true", help="Also print the full field inventory"
    )
    template_parser.set_defaults(func=cmd_template)

    demo_parser = subparsers.add_parser("demo", help="Run the bundled example end-to-end")
    demo_parser.add_argument("--output", default=str(CONFIG.output_dir))
    demo_parser.add_argument("--save", action="store_true")
    _add_llm_flags(demo_parser)
    demo_parser.set_defaults(func=cmd_demo)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.log_level or CONFIG.log_level)
    try:
        return int(args.func(args))
    except Exception as exc:  # pragma: no cover - top-level guard
        logger.exception("Command failed")
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
