#!/usr/bin/env python3
"""Football-only PushPlus for immutable 21:00 grading baseline and twelve hourly reports.

The scheduled final's score source is never replaced by an update.
Requires a separate explicit phase and SHA-matching frozen reference.
Uses the same compact HTML sender interface as NBA, not its data/model.
"""
from __future__ import annotations
import argparse,hashlib,json,os,sys
from pathlib import Path
from contextlib import contextmanager
from datetime import datetime
import http.client
import ssl
from football_jc_capture_slot import BEIJING, validate_send_window
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"analysis"))
import football_forecast_contract as contract
import football_jc_final_2130 as final
import football_jc_report as report
sys.path.insert(0,str(Path(__file__).resolve().parent))
from pushplus_mobile import send, MAX_BYTES, PushPlusSendError, save_status

def football_transport(check_window):
    """Retry only a failed connection. Never repeat an HTTP request."""
    @contextmanager
    def open_once(req, timeout):
        for attempt in (1, 2):
            conn = http.client.HTTPSConnection(req.host, timeout=8)
            try:
                conn.connect()
            except OSError as exc:
                conn.close()
                if attempt == 1 and not isinstance(exc, ssl.SSLCertVerificationError):
                    continue
                raise PushPlusSendError("FOOTBALL_CONNECT_FAILED_BEFORE_POST", {
                    "state": "NOT_SENT", "phase": "connect", "attempts": attempt,
                    "failure_type": type(exc).__name__}) from None
            break
        try:
            try:
                check_window()
            except ValueError:
                raise PushPlusSendError("FOOTBALL_WINDOW_CLOSED_BEFORE_POST", {
                    "state": "NOT_SENT", "phase": "window"}) from None
            conn.sock.settimeout(timeout)
            phase = "post"
            try:
                conn.request("POST", req.selector, body=req.data, headers=dict(req.header_items()))
                phase = "response"
                with conn.getresponse() as res:
                    yield res
            except PushPlusSendError:
                raise
            except (OSError, http.client.HTTPException, RuntimeError) as exc:
                raise PushPlusSendError("FOOTBALL_POST_OUTCOME_UNKNOWN", {
                    "state": "SEND_OUTCOME_UNKNOWN", "phase": phase,
                    "failure_type": type(exc).__name__, "connection_attempts": attempt}) from None
        finally:
            conn.close()
    return open_once


def check_daytime(slot, sale_day, now=None):
    now = now or datetime.now(BEIJING)
    if now.astimezone(BEIJING).strftime("%Y%m%d") != sale_day:
        raise ValueError("FOOTBALL_WRONG_SALE_DAY")
    validate_send_window(slot, now)


def prepare(forecast,mode,lock=None,comparison=None,daytime_slot=None,movement=None):
    if not contract.compatible(forecast):
        raise ValueError("MUST_SEND_SINGLE_INTEGRATED_FOOTBALL_MODEL")
    if not forecast.get("games"):
        raise ValueError("NO_FOOTBALL_GAMES_TO_PUSH")
    if mode=="final":
        if not isinstance(lock,dict) or lock.get("schema_version")!=final.VERSION:
            raise ValueError("MUST_HAVE_FROZEN_FINAL")
        if final.sha(forecast)!=lock.get("final_forecast_sha256"):
            raise ValueError("FROZEN_FINAL_FORECAST_CONTENT_MISMATCH")
        label="21:30历史基准答卷"
    elif mode=="update":
        if not isinstance(lock,dict) or lock.get("schema_version")!=final.VERSION:
            raise ValueError("MUST_COMPARE_TO_ORIGINAL_FROZEN_FINAL")
        if not isinstance(comparison,dict) or comparison.get("schema_version")!="football-jc-0630-vs-final-v1":
            raise ValueError("MUST_HAVE_0630_COMPARISON")
        if comparison.get("compared_to_only_2130_sha256")!=lock.get("final_forecast_sha256"):
            raise ValueError("0630_WRONG_FINAL_COMPARISON")
        if final.sha(forecast)!=comparison.get("current_forecast_sha256"):
            raise ValueError("0630_CURRENT_FORECAST_MISMATCH")
        label="06:30更新｜对比21:30历史基准"
    elif mode=="morning-standalone":
        if lock is not None or comparison is not None:
            raise ValueError("MISSING_BASELINE_MODE_CANNOT_PRETEND_LOCKED")
        label="06:30赛前研判｜21:30基准缺失，不能对照"
    elif mode=="daytime":
        if lock is not None or comparison is not None:
            raise ValueError("DAYTIME_MUST_NOT_READ_YESTERDAY_BASELINE")
        if daytime_slot not in tuple(f"{h:02d}00" for h in range(12,24)):
            raise ValueError("UNRECOGNIZED_DAYTIME_CAPTURE_SLOT")
        label=daytime_slot[:2]+":00赛前研判"
        if all(game.get("status") == "INSUFFICIENT_FORM" for game in forecast["games"]):
            label=daytime_slot[:2]+":00赛前数据不足"
    else:raise ValueError("INVALID_FOOTBALL_SEND_SLOT")
    title="北京时间"+str(forecast.get("beijing_date"))+" 足球研判｜"+label
    html=report.render_push(forecast, comparison, movement)
    return {"title":title,"html":html}

def compact_html(forecast,comparison,mode,movement):
    return report.render_push(forecast, comparison, include_notes=False)


def payload_size(payload,token):
    return len(json.dumps({"token":token,"title":payload["title"],
                           "content":payload["html"],"template":"html",
                           "channel":"wechat"},ensure_ascii=False).encode("utf-8"))

def fit_payload(payload,forecast,comparison,mode,movement,token):
    if payload_size(payload,token)<=MAX_BYTES:return payload
    compact=compact_html(forecast,comparison,mode,movement)
    revised={**payload,"html":compact}
    if payload_size(revised,token)>MAX_BYTES:
        raise ValueError("FOOTBALL_COMPACT_PAYLOAD_TOO_LARGE_NO_MATCHES_DROPPED")
    return revised

def cli():
    ap=argparse.ArgumentParser()
    ap.add_argument("--forecast",required=True)
    ap.add_argument("--locked")
    ap.add_argument("--mode",required=True,choices=("final","update","daytime","morning-standalone"))
    ap.add_argument("--daytime-slot")
    ap.add_argument("--comparison")
    ap.add_argument("--movement")
    ap.add_argument("--html-out",required=True)
    ap.add_argument("--status-out",required=True)
    ap.add_argument("--send",action="store_true")
    ap.add_argument("--preflight",action="store_true",help="Validate payload before acquiring immutable send claim")
    a=ap.parse_args()
    def read(p):
        b=Path(p).read_bytes()
        if len(b)>25_000_000:raise ValueError("FOOTBALL_PUSH_INPUT_TOO_LARGE")
        return json.loads(b)
    forecast=read(a.forecast)
    lock=read(a.locked) if a.locked else None
    comparison=read(a.comparison) if a.comparison else None
    movement=read(a.movement) if a.movement else None
    payload=prepare(forecast,a.mode,lock,comparison,a.daytime_slot,movement)
    token=os.environ.get("FOOTBALL_PUSHPLUS_TOKEN") or ""
    payload=fit_payload(payload,forecast,comparison,a.mode,movement,token)
    out=Path(a.html_out);out.parent.mkdir(parents=True,exist_ok=True)
    out.write_text(payload["html"],encoding="utf-8")
    status={"status":"PREVIEW_ONLY","slot":a.mode,
            "payload_sha256":hashlib.sha256(payload["html"].encode()).hexdigest()}
    if a.send:
        if not token:raise ValueError("FOOTBALL_PUSHPLUS_TOKEN_MISSING")
        transport = None
        if a.mode == "daytime":
            day = os.environ.get("FOOTBALL_SALE_DAY", "")
            status.update(sale_day=day, daytime_slot=a.daytime_slot)
            transport = football_transport(lambda: check_daytime(a.daytime_slot, day))
        try:response=send(payload,token,transport=transport)
        except PushPlusSendError as exc:
            status.update(status=exc.details.get("state", "SEND_FAILED"),api_response=exc.details)
            save_status(a.status_out,status)
            raise
        status.update(status="API_ACCEPTED_NOT_DEVICE_CONFIRMED",api_response=response)
    path=Path(a.status_out);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(status,ensure_ascii=False,indent=2)+"\n","utf-8")
    print("FOOTBALL_SINGLE_JC_PUSH",status["status"],a.mode,"bytes",payload_size(payload,token))
if __name__=="__main__":cli()
