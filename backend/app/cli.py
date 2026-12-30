"""One-shot command line entry points (no Celery, no Redis). Used by the GitHub Actions workflow.

  python -m app.cli run        # restore files, run due slots, send pass, reply poll, daily upkeep
  python -m app.cli run --now  # also force a discovery run right now
  python -m app.cli restore    # only restore resumes/profile from the database
  python -m app.cli scan       # index resumes in assets/resumes/ and store copies in the database (run once locally)
  python -m app.cli push-profile  # store assets/profile/candidate_profile.json in the database
  python -m app.cli status     # print scheduler and LLM router status
  python -m app.cli verification-reasons  # rank why drafts fail verification (most common first)
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from .db import SessionLocal
from .services import llm, scheduling
from .services.restore import restore_files
from .services.runner import run_cycle


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="app.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("--now", action="store_true", help="force a discovery run now")
    sub.add_parser("restore"); sub.add_parser("status"); sub.add_parser("scan"); sub.add_parser("push-profile"); sub.add_parser("verification-reasons")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    with SessionLocal() as db:
        if args.cmd == "run":
            try:
                out = run_cycle(db, force=args.now)
            except Exception:
                logging.getLogger("app.cli").exception("run failed")
                return 1
        elif args.cmd == "restore":
            out = restore_files(db)
        elif args.cmd == "scan":
            from .services.resume_engine import scan_resume_directory
            out = scan_resume_directory(db)
        elif args.cmd == "verification-reasons":
            from .services.verification_stats import failure_reasons
            out = failure_reasons(db)
        elif args.cmd == "push-profile":
            from .services import candidate
            out = candidate.save_profile(candidate.load_profile(), db)
        else:
            from .services.common import get_all_settings
            cfg = get_all_settings(db)
            out = {"scheduler_paused": cfg["scheduler_paused"], "weekday": cfg["weekday_schedule"],
                   "weekend": cfg["weekend_schedule"], "llm": llm.router_status()}
    print(json.dumps(out, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
