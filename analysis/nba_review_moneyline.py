"""Adjust only NBA moneyline probabilities from errors in verified pre-tip forecasts."""
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import NormalDist
from hashlib import sha256

import nba_final_review_gate as gate
from nba_five_market_settlement import settle
from nba_injury_probability import finite, stamp

NORMAL = NormalDist()
PRIOR_GAMES = 8


def known_at(folder, receipt, legacy):
    if receipt.get("accepted_at_utc"):
        return stamp(receipt["accepted_at_utc"])
    # Authenticate the bytes before using the recorded commit time for old receipts.
    proof = legacy.get(folder.name)
    if proof and sha256((folder / "settlement.json").read_bytes()).hexdigest() == proof["sha256"]:
        return stamp(proof["archived_at_utc"])
    return None


def settled_errors(root, folder, cutoff, legacy):
    day = folder.name
    if not gate.reviewed(root, day):
        return []
    available = known_at(folder, gate.read_json(folder / "2200.json"), legacy)
    if available is None or available >= cutoff:
        return []
    path = gate.frozen_source(root, day)
    if path is None:
        return []
    frozen = gate.read_json(path)
    board = stamp(frozen["board_capture_utc"])
    slot = datetime.fromisoformat(day + "T21:00:00").replace(tzinfo=gate.BJ) - timedelta(days=1)
    generated = stamp(frozen.get("analysis_generated_at_utc") or frozen["board_capture_utc"])
    if not (slot <= board <= slot + timedelta(minutes=10) and generated and board <= generated):
        return []
    settlement = gate.read_json(folder / "settlement.json")
    scores = {str(g["nba_game_id"]): {"completed": True, "home_points": g["home_points"],
                                      "away_points": g["away_points"]} for g in settlement["games"]}
    if settle(frozen, scores, day) != settlement:
        return []
    errors = []
    for game, grade in zip(frozen["games"], settlement["games"]):
        gid = str(game["nba_game_id"])
        score = scores[gid]
        tip = stamp(game["tipoff_beijing"])
        margin = finite(game.get("model_margin_home_minus_away"))
        if margin is None or not generated < tip < available:
            continue
        if not any(m["outcome"] in ("HIT", "MISS") for m in grade["markets"].values()):
            continue
        error = score["home_points"] - score["away_points"] - margin
        errors.append((gid, game["home_team"], game["away_team"], error))
    return errors


def history(root, cutoff):
    teams = defaultdict(list)
    seen = set()
    skipped = []
    if cutoff is not None:
        try:
            legacy = gate.read_json(Path(root) / "config/nba_legacy_settlement_times.json")
        except (OSError, ValueError):
            legacy = {}
            skipped.append("legacy timestamps")
        for folder in sorted((Path(root) / "reports/five-market-settled").glob("????-??-??")):
            if folder.name > cutoff.astimezone(gate.BJ).date().isoformat():
                continue
            try:
                errors = settled_errors(root, folder, cutoff, legacy)
            except (ValueError, TypeError, KeyError, AttributeError, OSError):
                skipped.append(folder.name)
                continue
            for gid, home, away, error in errors:
                if gid not in seen:
                    teams[home].append(error)
                    teams[away].append(-error)
                    seen.add(gid)
    return teams, skipped


def correct(prediction, game, teams):
    home = teams.get(game.get("home_team"), ())
    away = teams.get(game.get("away_team"), ())
    probability = finite(prediction.get("moneyline_home_probability"))
    sigma = finite(prediction.get("margin_sigma"))
    if (not home and not away) or probability is None or not 0 < probability < 1 or not sigma or sigma <= 0:
        return prediction
    delta = (sum(home) / (PRIOR_GAMES + len(home)) - sum(away) / (PRIOR_GAMES + len(away))) / 2
    equivalent_margin = NORMAL.inv_cdf(probability) * sigma + delta
    adjusted = NORMAL.cdf(equivalent_margin / sigma)
    return {**prediction, "moneyline_home_probability": adjusted, "moneyline_away_probability": 1 - adjusted,
            "review_moneyline": {"version": "team-margin-residual-v1", "home_games": len(home),
                                 "away_games": len(away), "delta_points": delta,
                                 "moneyline_margin": equivalent_margin, "base_home_probability": probability}}
