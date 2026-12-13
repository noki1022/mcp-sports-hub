#!/usr/bin/env python3
"""Read-only, source-backed cross-sport pipeline health audit.

Uses GitHub's actual scheduled run timestamps and immutable Release assets.
Never equates a successful Action with a handset-delivered PushPlus message.
This script does not fetch model inputs, execute training, or alter predictions.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo
from sports_runner_prewarm import prepared_target

BJ = ZoneInfo("Asia/Shanghai")
FOOTBALL = "Football JC hourly 12:00–23:00; 21:00 immutable grading baseline"
NBA_DAY = "Titan007 scheduled full-board NBA analysis and PushPlus delivery"
NBA_SILENT = "NBA silent 00-06 hourly five-market as-of capture (no PushPlus)"
NBA_2130 = "NBA PRIORITY 21:30 Beijing pre-cutoff report"
NBA_0630 = "NBA PRIORITY 06:30 Beijing morning full report"
RUN_NAMES = frozenset((FOOTBALL, NBA_DAY, NBA_SILENT, NBA_2130, NBA_0630))
PATH_TO_WORKFLOW = {
    ".github/workflows/football-007-live-capture.yml": FOOTBALL,
    ".github/workflows/titan007-three-analysis.yml": NBA_DAY,
    ".github/workflows/nba-silent-overnight-hourly.yml": NBA_SILENT,
    ".github/workflows/nba-priority-2130.yml": NBA_2130,
    ".github/workflows/nba-priority-0630.yml": NBA_0630,
}
PRIORITY = frozenset((FOOTBALL, NBA_DAY))
MAX_SCHEDULE_LATENESS_MINUTES = 180
SENDER_NAMES = (
    "Send complete iPhone full-board NBA analysis",
    "Send phone-friendly three-play integrated forecast",
    "Send exactly one football message per scheduled",
    "Push full-board priority analysis to iPhone",
    "Push full-board priority analysis to iPhone before morning",
)
SCHEMA = "sports-cross-chain-actual-evidence-audit-v1"


def when(v):
    if not isinstance(v, str):
        raise ValueError("MISSING_TIMESTAMP")
    d = datetime.fromisoformat(v.replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("NAIVE_TIMESTAMP")
    return d.astimezone(timezone.utc)


def expected_slots(now, horizon_hours=24, grace_minutes=180):
    """Return fully matured slots; use UTC internally and Beijing local clock."""
    start = (now - timedelta(hours=horizon_hours)).astimezone(BJ).date()
    end = now.astimezone(BJ).date()
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        schedule = [(h, 0, sport) for sport in (FOOTBALL, NBA_DAY) for h in range(12, 24)]
        for hour, minute, workflow in schedule:
            planned = datetime(day.year, day.month, day.day, hour, minute, tzinfo=BJ)
            instant = planned.astimezone(timezone.utc)
            if now - timedelta(hours=horizon_hours) <= instant <= now - timedelta(minutes=grace_minutes):
                yield {"workflow": workflow, "slot_beijing": planned.isoformat(), "planned": instant}


def canonical_workflow(run):
    """Actions run 'name' may be dynamic (NBA slot) or stale after workflow rename."""
    path = run.get("path")
    if isinstance(path, str):
        return PATH_TO_WORKFLOW.get(path.split("@", 1)[0])
    # Only older / synthetic records lacking a canonical workflow path use names.
    name = run.get("name")
    if name in RUN_NAMES:
        return name
    if isinstance(name, str) and name.startswith("NBA full report | slot="):
        return NBA_DAY
    return None


def advertised_cron(run):
    """Read only the real dynamic NBA run-name's slot, never derive from start time."""
    for key in ("name", "display_title"):
        value = run.get(key)
        if not isinstance(value, str):
            continue
        match = re.search(r"\b(?:slot|cron)=(\d{1,2} \d{1,2} \* \* \*)", value)
        if match:
            return match.group(1)
    return None


def trigger_candidates(slot):
    """Only the original exact-hour trigger is canonical; no compensation."""
    return [slot["planned"]]


def declared_slot_match(slot, run):
    """Explicit UTC cron must match its canonical slot, including retry triggers."""
    declared = advertised_cron(run)
    if declared is None:
        return None
    created = when(run["created_at"])
    for trigger in trigger_candidates(slot):
        expression = f"{trigger.minute} {trigger.hour} * * *"
        delay = (created - trigger).total_seconds() / 60
        if expression == declared and 0 <= delay <= MAX_SCHEDULE_LATENESS_MINUTES:
            return round(delay, 2)
    return None


def verified_football_recovery(run, slot):
    """Count only self-labelled exact-date/cron recoveries, never manual runs.

    This attests workflow arguments and slot identity, not Cloudflare origin.
    Only the external Worker's production logs can prove that origin.
    """
    if run.get("event") != "workflow_dispatch":
        return False
    route = "nba" if slot["workflow"] == NBA_DAY else "football"
    if prepared_target(run, route) == slot["planned"]:
        return True
    if slot["workflow"] == NBA_DAY:
        name = run.get("display_title") or run.get("name") or ""
        local = slot["planned"].astimezone(BJ)
        expected = "NBA full report | slot=" + local.strftime("%H%M") + " | date=" + (local.date()+timedelta(days=1)).isoformat()
        lag = (when(run["created_at"])-slot["planned"]).total_seconds()/60
        return name == expected and 0 <= lag <= MAX_SCHEDULE_LATENESS_MINUTES
    if slot["workflow"] != FOOTBALL:
        return False
    name = run.get("display_title") or run.get("name") or ""
    if not isinstance(name, str):
        return False
    match = re.fullmatch(r"Football 007 \| cron=(\d{1,2} \d{1,2} \* \* \*) \| day=(\d{4}-\d{2}-\d{2})", name)
    return bool(match and match.group(2) == slot["planned"].astimezone(BJ).date().isoformat()
                and declared_slot_match(slot, run) is not None)


def chronological_assignments(slots, runs):
    """Group declared runs by original slot, with one fallback for legacy runs.

    Use time inference only if no declared run covers that slot.
    """
    edges = []
    for i, slot in enumerate(slots):
        planned = slot["planned"]
        for run in runs:
            if canonical_workflow(run) != slot["workflow"]:
                continue
            if run.get("event") != "schedule" and not verified_football_recovery(run, slot):
                continue
            if type(run.get("id")) is not int:
                continue
            lag = (when(run["created_at"]) - planned).total_seconds() / 60
            route = "nba" if slot["workflow"] == NBA_DAY else "football"
            if prepared_target(run, route) == planned:
                edges.append((0, 0, i, run["id"]))
                continue
            if lag < 0:
                continue
            declared = advertised_cron(run)
            if declared is not None:
                if declared_slot_match(slot, run) is None:
                    continue
            elif lag > MAX_SCHEDULE_LATENESS_MINUTES:
                continue
            edges.append((0 if declared or run["event"] == "workflow_dispatch" else 1, lag, i, run["id"]))
    allocated = {}
    claimed = set()
    by_id = {r["id"]: r for r in runs}
    for inferred, lag, index, rid in sorted(edges):
        if rid in claimed or (inferred and index in allocated):
            continue
        allocated.setdefault(index, []).append((by_id[rid], round(lag, 2)))
        claimed.add(rid)
    return allocated


def priority_send_evidence(run, jobs):
    """Return API step evidence, not a claim that a phone actually received it."""
    if jobs is None:
        return "JOB_STEPS_NOT_QUERIED"
    if not isinstance(jobs, list):
        raise ValueError("INVALID_PRIORITY_JOBS")
    found = []
    for job in jobs:
        if not isinstance(job, dict):
            raise ValueError("INVALID_PRIORITY_JOB")
        for step in job.get("steps") or []:
            if any(str(step.get("name", "")).startswith(prefix) for prefix in SENDER_NAMES):
                found.append(step.get("conclusion"))
    if not found:
        return "NO_SEND_STEP_FOUND"
    if "success" in found:
        return "SEND_STEP_SUCCESS_API_STATUS_REQUIRES_RECEIPT"
    if "failure" in found:
        return "SEND_STEP_FAILED"
    if "skipped" in found:
        return "SEND_STEP_SKIPPED"
    return "SEND_STEP_INCOMPLETE"


def release_assets(releases):
    data = {}
    for release in releases:
        tag = release.get("tag_name")
        if isinstance(tag, str) and re.fullmatch(r"football-007-raw-\d{8}", tag):
            data[tag] = {a["name"] for a in release.get("assets", [])
                         if isinstance(a, dict) and isinstance(a.get("name"), str)}
    return data


def review_evidence(releases, nba_root, now, grace_minutes):
    """Audit archived scorecards and provider receipts independently of run badges."""
    local = now.astimezone(BJ)
    mature = local - timedelta(minutes=grace_minutes)
    delivery_day = mature.date() - timedelta(days=mature.hour < 13)
    football_day = delivery_day - timedelta(days=1)
    stamp = football_day.strftime("%Y%m%d")
    tags = {row.get("tag_name"): {asset["name"] for asset in row.get("assets", [])}
            for row in releases}
    tag = "football-jc-review-latest-" + stamp
    assets = tags.get(tag, set())
    rows = [{
        "sport": "football", "day": football_day.isoformat(),
        "archive": f"{tag}.zip" in assets,
        "claimed": f"{tag}-push-1300.claim.json" in assets,
        "accepted": f"{tag}-push-1300.accepted.json" in assets,
        "raw_evidence_observed": bool(tags.get("football-007-raw-" + stamp)),
    }]
    days = {local.date().isoformat(), (local.date() - timedelta(days=1)).isoformat()}
    for marker in nba_root.glob("????-??-??/awaiting-finals.json"):
        if not (marker.parent / "2200.json").is_file():
            days.add(marker.parent.name)
    for day in sorted(days):
        folder = nba_root / day
        receipt = folder / "2200.json"
        data = json.loads(receipt.read_text(encoding="utf-8")) if receipt.is_file() else {}
        rows.append({
            "sport": "nba", "day": day,
            "archive": all((folder / name).is_file() for name in ("settlement.json", "report.html")),
            "claimed": (folder / "push.claim.json").is_file(),
            "accepted": data.get("date") == day and data.get("state") == "API_ACCEPTED_NOT_DEVICE_CONFIRMED",
            "tracking_official_finals": (folder / "awaiting-finals.json").is_file(),
        })
    return rows


def audit(runs, releases, archive_branch, now, horizon_hours=24, grace_minutes=180,
          priority_jobs=None, nba_receipts=None, nba_reviews_root=None, nba_quality=None,
          football_receipts=None):
    now = now.astimezone(timezone.utc)
    slots = sorted(expected_slots(now, horizon_hours, grace_minutes),
                   key=lambda x: (x["planned"], x["workflow"]))
    scheduled, found, problems, push_evidence = [], [], [], []
    artifacts = release_assets(releases)
    unique_runs = {}
    for run in runs:
        if not isinstance(run, dict) or run.get("event") not in ("schedule", "workflow_dispatch"):
            continue
        if run["event"] == "workflow_dispatch" and canonical_workflow(run) not in (FOOTBALL, NBA_DAY):
            continue
        rid = run.get("id")
        if type(rid) is not int or not isinstance(run.get("created_at"), str):
            continue
        if canonical_workflow(run) is None:
            continue
        if rid in unique_runs and unique_runs[rid] != run:
            raise ValueError("CONFLICTING_GITHUB_RUN_ID")
        unique_runs[rid] = run
    assigned = chronological_assignments(slots, list(unique_runs.values()))
    for i, slot in enumerate(slots):
        attempts = assigned.get(i, [])
        local = slot["planned"].astimezone(BJ)
        slot_code = local.strftime("%H%M")
        day = local.strftime("%Y%m%d")
        names = artifacts.get("football-007-raw-" + day, set())
        nba_receipt = (nba_receipts or {}).get(((local.date() + timedelta(days=1)).isoformat(), slot_code))
        accepted_run_id = None
        if slot["workflow"] == NBA_DAY and nba_receipt:
            accepted_run_id = next((r["id"] for r, _ in attempts
                                    if str(r["id"]) == str(nba_receipt.get("run_id"))), None)
        receipt = (f"football-push-{day}-{slot_code}.accepted.json" in names
                   if slot["workflow"] == FOOTBALL else accepted_run_id is not None)
        football_receipt=(football_receipts or {}).get((day,slot_code)) if slot["workflow"]==FOOTBALL else None
        if slot["workflow"] == FOOTBALL and football_receipts is not None:
            # In receipt-audit mode a green job or an asset name is insufficient.
            api = football_receipt.get("api_response") if isinstance(football_receipt, dict) else None
            valid = (isinstance(api, dict) and api.get("api_code") == 200
                     and football_receipt.get("status") == "API_ACCEPTED_NOT_DEVICE_CONFIRMED"
                     and football_receipt.get("daytime_slot", slot_code) == slot_code
                     and football_receipt.get("sale_day", day) == day)
            if valid:
                try:
                    when(api["accepted_at_utc"])
                except (TypeError, AttributeError, KeyError, ValueError):
                    valid = False
            if not receipt or not valid:
                claimed = f"football-push-{day}-{slot_code}.claim.json" in names
                code = ("FOOTBALL_ACCEPTANCE_RECEIPT_INVALID" if receipt else
                        "FOOTBALL_CLAIM_WITHOUT_ACCEPTANCE" if claimed else
                        "FOOTBALL_ACCEPTANCE_MISSING")
                problems.append({"severity":"critical","code":code,
                    "workflow":slot["workflow"],"slot":slot["slot_beijing"]})
                receipt = False
                football_receipt = None
            elif api.get("execution_id"):
                accepted_run_id = next((r["id"] for r, _ in attempts
                                        if str(r["id"]) == str(api["execution_id"])), None)
        quality=(nba_quality or {}).get(((local.date()+timedelta(days=1)).isoformat(),slot_code)) if slot["workflow"]==NBA_DAY else None
        delivery_delay=None
        accepted_at=((nba_receipt or {}).get("accepted_at_utc") if slot["workflow"]==NBA_DAY else
            ((football_receipt or {}).get("api_response") or {}).get("accepted_at_utc"))
        if receipt and accepted_at:
            delivery_delay=round((when(accepted_at)-slot["planned"]).total_seconds(),1)
            if delivery_delay<0:
                problems.append({"severity":"critical","code":"API_RECEIPT_BEFORE_SCHEDULED_SLOT",
                    "workflow":slot["workflow"],"slot":slot["slot_beijing"],"delay_seconds":delivery_delay})
            elif delivery_delay>15*60:
                problems.append({"severity":"warning","code":"PUSH_API_ACCEPTED_LATE",
                    "workflow":slot["workflow"],"slot":slot["slot_beijing"],"delay_seconds":delivery_delay})
        # Evaluate all declared attempts. Prefer the run named by the receipt,
        # then the earliest successful attempt, while keeping every attempt visible.
        run, lag = min(attempts, key=lambda item: (
            item[0]["id"] != accepted_run_id,
            item[0].get("conclusion") != "success", item[1]),
            default=(None, None))
        scheduled.append({"workflow": slot["workflow"], "beijing_slot": slot["slot_beijing"],
                          "run_id": run.get("id") if run else None,
                          "attempts": [{"run_id": r["id"], "conclusion": r.get("conclusion"),
                                        "delay_minutes": delay} for r, delay in attempts],
                          "pushplus_api_receipt": "ACCEPTED" if receipt else "NOT_OBSERVED",
                          "content_quality":quality,"delivery_delay_seconds":delivery_delay,
                          "schedule_delay_minutes": lag,
                          "recovered_via_workflow_dispatch": bool(run and run.get("event") == "workflow_dispatch"),
                          "cron_verified_from_run_name": bool(run and advertised_cron(run))})
        if run is None:
            problems.append({"severity": "critical", "code": "SCHEDULED_RUN_NOT_OBSERVED",
                             "workflow": slot["workflow"], "slot": slot["slot_beijing"]})
            continue
        found.append(run["id"])
        if quality:
            if quality["missing_jingcai_numbers"] or quality["missing_jingcai_directions"]:
                problems.append({"severity":"critical","code":"NBA_JINGCAI_CONTENT_INCOMPLETE",
                    "workflow":slot["workflow"],"slot":slot["slot_beijing"],"content_quality":quality})
            if quality["provisional_injury_games"]:
                problems.append({"severity":"warning","code":"NBA_INJURY_MODEL_PROVISIONAL",
                    "workflow":slot["workflow"],"slot":slot["slot_beijing"]})
        state, conclusion = run.get("status"), run.get("conclusion")
        if state != "completed" or conclusion != "success":
            problems.append({"severity": "critical", "code": "RUN_NOT_SUCCESSFUL",
                             "workflow": slot["workflow"], "slot": slot["slot_beijing"],
                             "run_id": run["id"], "state": state, "conclusion": conclusion})
        if lag > 15:
            problems.append({"severity": "warning", "code": "RUN_TRIGGERED_LATE",
                             "workflow": slot["workflow"], "slot": slot["slot_beijing"],
                             "run_id": run["id"], "delay_minutes": lag})
        if lag > 30 and not advertised_cron(run):
            problems.append({"severity": "warning", "code": "SLOT_INFERRED_FROM_TIME_NOT_CRON",
                             "workflow": slot["workflow"], "slot": slot["slot_beijing"],
                             "run_id": run["id"], "delay_minutes": lag})
        if slot["workflow"] == FOOTBALL and state == "completed":
            prefixes = tuple(f"football-007-raw-{day}-run-{r['id']}-attempt-" for r, _ in attempts)
            if not any(n.startswith(prefixes) and n.endswith(".zip") for n in names):
                problems.append({"severity": "critical", "code": "FOOTBALL_ORIGINAL_RAW_NOT_ARCHIVED",
                                 "workflow": FOOTBALL, "slot": slot["slot_beijing"],
                                 "run_id": run["id"], "release_tag": "football-007-raw-" + day})
        if not receipt and nba_reviews_root is not None:
            problems.append({"severity": "warning", "code": "PREGAME_PUSH_RECEIPT_NOT_OBSERVED",
                             "workflow": slot["workflow"], "slot": slot["slot_beijing"],
                             "run_id": run["id"]})
        if slot["workflow"] in PRIORITY and slot["planned"].astimezone(BJ).strftime("%H:%M") == "21:00":
            jobs = (priority_jobs or {}).get(str(run["id"]))
            proof = "API_ACCEPTED_RECEIPT" if receipt else priority_send_evidence(run, jobs)
            push_evidence.append({"workflow": slot["workflow"], "beijing_slot": slot["slot_beijing"],
                                  "run_id": run["id"], "api_step_state": proof,
                                  "device_delivery": "NOT_VERIFIED"})
            if not receipt and proof in ("SEND_STEP_FAILED", "SEND_STEP_SKIPPED", "NO_SEND_STEP_FOUND"):
                problems.append({"severity": "warning", "code": "PRIORITY_PUSH_NOT_CONFIRMED",
                                 "workflow": slot["workflow"], "slot": slot["slot_beijing"],
                                 "run_id": run["id"], "api_step_state": proof})
    branch_sha = None
    if isinstance(archive_branch, dict):
        branch_sha = ((archive_branch.get("commit") or {}).get("sha") or None)
    if not isinstance(branch_sha, str) or not re.fullmatch(r"[0-9a-f]{40}", branch_sha):
        problems.append({"severity": "critical", "code": "NBA_LONG_TERM_RAW_BRANCH_UNAVAILABLE"})
    reviews = (review_evidence(releases, nba_reviews_root, now, grace_minutes)
               if nba_reviews_root is not None else [])
    for review in reviews:
        code = None
        if review["accepted"] and not review["archive"]:
            code = "REVIEW_RECEIPT_WITHOUT_ARCHIVE"
        elif not review["accepted"] and (review["claimed"] or review["archive"]):
            code = "REVIEW_PUSH_RECEIPT_NOT_OBSERVED"
        elif review.get("raw_evidence_observed") and not review["archive"]:
            code = "FOOTBALL_REVIEW_ARCHIVE_NOT_OBSERVED"
        if code:
            problems.append({"severity": "warning", "code": code,
                             "workflow": review["sport"], "slot": review["day"]})
    critical = sum(p["severity"] == "critical" for p in problems)
    warnings = sum(p["severity"] == "warning" for p in problems)
    covered = len(scheduled)
    return {"schema_version": SCHEMA, "checked_at_utc": now.isoformat(),
            "timezone": "Asia/Shanghai", "window_hours": horizon_hours,
            "grace_minutes": grace_minutes, "expected_slots": covered,
            "observed_slots": len(found), "observed_distinct_run_ids": len(set(found)),
            "nba_archive_branch_head": branch_sha,
            "football_raw_release_tags_examined": sorted(artifacts),
            "critical_count": critical, "warning_count": warnings,
            "status": "CRITICAL" if critical else "WARNING" if warnings else "OK",
            "issues": problems, "slots": scheduled, "priority_delivery_evidence": push_evidence,
            "review_delivery_evidence": reviews,
            "limitations": [
                "Cloudflare recovery workflow_dispatch run-name is slot evidence, NOT proof of Worker origin without Worker Cron logs",
                "Actual schedule trigger expression is unavailable for non-dynamic GitHub runs; time-only association can be ambiguous",
                "A completed/green run does NOT prove model, push or review steps actually executed",
                "A successful send step is not a handset receipt; inspect verified API response and phone delivery separately",
                "GitHub cron can be late or absent; a missing run is not proof of an off-day",
                "NBA archive branch existence does not prove every original run was backed up",
                "Release asset names do not verify original bytes; SHA manifests require a separate restore test",
                "Official results and sealed predictions are required for scoring; no inferred FT data",
            ]}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--runs-page", action="append", required=True)
    p.add_argument("--releases", required=True)
    p.add_argument("--archive-branch", required=True)
    p.add_argument("--priority-jobs-dir")
    p.add_argument("--nba-receipts-root", type=Path)
    p.add_argument("--nba-reviews-root", type=Path)
    p.add_argument("--football-receipts-dir", type=Path)
    p.add_argument("--out", required=True)
    p.add_argument("--now-utc")
    p.add_argument("--horizon-hours", type=int, default=24)
    p.add_argument("--grace-minutes", type=int, default=180)
    p.add_argument("--strict", action="store_true")
    args = p.parse_args()
    if not 1 <= args.horizon_hours <= 72 or not 30 <= args.grace_minutes <= 360:
        p.error("UNSAFE_AUDIT_WINDOW")
    runs = []
    for filename in args.runs_page:
        page = json.loads(Path(filename).read_text(encoding="utf-8"))
        if not isinstance(page.get("workflow_runs"), list):
            raise ValueError("BAD_GITHUB_RUNS_PAGE")
        runs.extend(page["workflow_runs"])
    releases = json.loads(Path(args.releases).read_text(encoding="utf-8"))
    branch = json.loads(Path(args.archive_branch).read_text(encoding="utf-8"))
    if not isinstance(releases, list):
        raise ValueError("BAD_RELEASE_LIST")
    now = when(args.now_utc) if args.now_utc else datetime.now(timezone.utc)
    priority_jobs = {}
    if args.priority_jobs_dir:
        for filename in sorted(Path(args.priority_jobs_dir).glob("*.json")):
            if not re.fullmatch(r"[0-9]{1,20}\.json", filename.name):
                raise ValueError("UNEXPECTED_PRIORITY_JOBS_FILENAME")
            data = json.loads(filename.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
                raise ValueError("BAD_PRIORITY_JOB_RESPONSE")
            priority_jobs[filename.stem] = data["jobs"]
    nba_receipts = {}
    nba_quality = {}
    if args.nba_receipts_root:
        for slot in expected_slots(now, args.horizon_hours, args.grace_minutes):
            if slot["workflow"] != NBA_DAY:
                continue
            local = slot["planned"].astimezone(BJ)
            day, clock = (local.date() + timedelta(days=1)).isoformat(), local.strftime("%H%M")
            filename = args.nba_receipts_root / day / f"{clock}.json"
            if filename.is_file():
                receipt = json.loads(filename.read_text(encoding="utf-8"))
                if (receipt.get("state") == "API_ACCEPTED_NOT_DEVICE_CONFIRMED"
                        and receipt.get("slot") == clock and receipt.get("target_date") == day):
                    nba_receipts[day, clock] = receipt
            forecast=args.nba_receipts_root.parent / "daily" / day / clock / "nba_five_market_forecast.json"
            if forecast.is_file():
                from nba_delivery_contract import content_quality
                nba_quality[day,clock]=content_quality(json.loads(forecast.read_text(encoding="utf-8")))
    football_receipts=None
    if args.football_receipts_dir:
        football_receipts={}
        for filename in sorted(args.football_receipts_dir.glob("*.json")):
            match=re.fullmatch(r"football-push-(\d{8})-((?:1[2-9]|2[0-3])00)\.accepted\.json",filename.name)
            if not match:raise ValueError("UNEXPECTED_FOOTBALL_RECEIPT_FILENAME")
            football_receipts[match.groups()]=json.loads(filename.read_text(encoding="utf-8"))
    result = audit(runs, releases, branch, now, args.horizon_hours, args.grace_minutes,
                   priority_jobs, nba_receipts, args.nba_reviews_root, nba_quality,football_receipts)
    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print("SPORTS_CHAIN_EVIDENCE_AUDIT", result["status"],
          "slots", result["expected_slots"], "observed", result["observed_slots"],
          "critical", result["critical_count"])
    for issue in result["issues"][:30]:
        print("::warning::SPORTS_CHAIN_" + issue["code"] + " " +
              issue.get("workflow", "") + " " + issue.get("slot", ""))
    if args.strict and result["critical_count"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
