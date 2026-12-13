#!/usr/bin/env python3
"""PushPlus delivery + compact HTML for iPhone NBA/CBA market/model reports.

No invented market orientation or betting tips. A HTTP 200 response is NOT enough:
only a parsed PushPlus JSON code==200 is API-accepted, not handset-delivered.
Secrets never written to HTML/status/logs. HTML uses simple inline styles for
WeChat's conservative renderer, readable at 320px. Dry-run needs no secrets.
"""
from __future__ import annotations

import argparse
import hashlib
from datetime import datetime,timezone
from html import escape
import json
import os
import re
from pathlib import Path
import sys
import urllib.error
import urllib.request
from pushplus_mobile_v2 import from_three
from pushplus_five_compact import render_compact, report_title

ENDPOINT="https://www.pushplus.plus/send"
TEMPLATE="html"
MAX_GAMES=16
MAX_BYTES=70000

def txt(value, fallback="—"):
    if value is None or value=="":return fallback
    return escape(str(value),quote=True)

def fmt(x, digits=1, sign=False):
    try:
        if x is None or x=="":return "—"
        x=float(x)
        if not (-10000<x<10000):return "—"
        return f"{x:+.{digits}f}" if sign else f"{x:.{digits}f}"
    except (ValueError,TypeError):return "—"

def pct(x):
    try:
        if x is None:return "—"
        v=float(x)
        return f"{v*100:.1f}%" if 0<=v<=1 else "—"
    except (ValueError,TypeError):return "—"

def read(path):
    if not path:return {}
    p=Path(path)
    if not p.is_file():return {}
    return json.loads(p.read_text(encoding="utf-8"))

def style(color="#24364b"):
    return f"font-family:-apple-system,BlinkMacSystemFont,Arial,sans-serif;font-size:14px;line-height:1.65;color:{color};"

def p(body):
    return "<p style='margin:5px 0;font-size:14px;line-height:1.65;'>"+body+"</p>"

def section(title,subtitle,body):
    return ("<div style='margin:12px 0;padding:12px;border:1px solid #e5eaf1;border-radius:10px;background:#fff;'>"
            "<div style='font-size:16px;font-weight:700;color:#172a40;'>"+title+"</div>"
            "<div style='font-size:12px;color:#6d7b8c;margin:3px 0 9px;'>"+subtitle+"</div>"
            +body+"</div>")

def header(label,target,summary):
    return ("<div style='padding:13px 12px;background:#f1f5fa;border-radius:10px;'>"
            "<div style='font-size:19px;font-weight:700;color:#14283e;'>"+txt(label)+"</div>"
            "<div style='font-size:12px;color:#526479;margin-top:4px;'>北京时间 · "+txt(target)+
            " · "+txt(summary)+"</div></div>")

def footer():
    return ("<div style='margin-top:14px;border-top:1px solid #e5eaf1;padding:10px 2px;color:#64748b;font-size:12px;line-height:1.7;'>"
            "采样时刻不是博彩公司报价发布时间。盘口方向、部分站点显示时区及伤停尚未独立证实。"
            "<strong>未通过校准与盘口方向验收前：NO_BET。</strong></div>")

def model_map(model):
    return {str(x.get("game_id")):x for x in model.get("games",[])}

def attach_five_market_fields(row, forecast):
    """Propagate the frozen per-game injury gate into the actual PushPlus renderer."""
    forecast = forecast or {}
    row["five_market_forecast"] = forecast
    row["injury_review"] = forecast.get("injury_review")
    row["final_signal_status"] = forecast.get(
        "final_signal_status", "PROVISIONAL_INJURY_UNVERIFIED")
    return row

def model_line(item):
    if not item:return p("<span style='color:#69788a;'>独立模型：当前无可验证结果</span>")
    m=item.get("model_probability") or {}
    total=fmt(item.get("total_mean"))
    margin=fmt(item.get("margin_mean_home_minus_away"),sign=True)
    return p("模型 · 主胜 <strong>"+pct(m.get("home"))+"</strong> / 客胜 <strong>"+
             pct(m.get("away"))+"</strong>　净胜分 "+margin+"　总分 "+total)

def market_line(label,market):
    source=market or {}
    op=(source.get("opening") or {}).get("line")
    cur=(source.get("current") or {}).get("line")
    return p(txt(label)+"　<strong>"+fmt(op)+" → "+fmt(cur)+"</strong>")

def three_report(joined,model,movement):
    games=joined.get("nba_cba_games",[])[:MAX_GAMES]
    predictions=model_map(model)
    moves={str(x.get("game_id")):x for x in movement.get("games",[])}
    title="NBA/CBA 赛前模型｜"+str(joined.get("requested_display_date","未知日期"))
    body=[header("NBA / CBA 赛前分析",joined.get("requested_display_date"),
                 "共 "+str(len(joined.get("nba_cba_games",[])))+" 场")]
    for g in games:
        gid=str(g.get("game_id"))
        obj=moves.get(gid,{})
        parts=[model_line(predictions.get(gid))]
        for market,label in (("full_spread","让分"),("full_total","总分")):
            parts.append(market_line(label,(g.get("markets") or {}).get(market)))
            d=((obj.get("changes") or {}).get("spread" if market=="full_spread" else "total") or {}).get("delta")
            if d is not None:parts.append(p("较上次变化 "+fmt(d,sign=True)))
        if obj.get("status"):parts.append(p("盘口观察："+txt(obj["status"])))
        parts.append(p("<strong>结论：数据不足以确认投注优势 · NO_BET</strong>"))
        subtitle=txt(g.get("league"))+" · "+txt(g.get("display_clock"))+" · #"+txt(gid)
        body.append(section(txt(g.get("home_team"))+" vs "+txt(g.get("away_team")),subtitle,"".join(parts)))
    if not games:body.append(p("当前没有匹配的 NBA/CBA 比赛，未发送空消息。"))
    body.append(footer())
    return title,"".join(body),len(games)

def hourly_report(movement,model,final_window):
    allgames=movement.get("games",[])
    pmap=model_map(model)
    final_ids={str(g.get("game_id")) for g in final_window.get("nba_cba_games",[])}
    flagged={"LINE_MOVE","WATER_MOVE","LINE_AND_WATER_MOVE"}
    significant=[g for g in allgames if g.get("status") in flagged or str(g.get("game_id")) in final_ids]
    target=movement.get("target_date","未知日期")
    body=[header("NBA / CBA 盘口异动",target,str(len(significant))+" 场需要关注")]
    for g in significant[:MAX_GAMES]:
        gid=str(g.get("game_id"))
        parts=[]
        for market,label in (("full_spread","全场让分"),("full_total","全场总分")):
            m=(g.get("markets") or {}).get(market) or {}
            prev=m.get("previous") or {}
            curr=m.get("current") or {}
            parts.append(p(txt(label)+"　<strong>"+fmt(prev.get("line"))+" → "+
                           fmt(curr.get("line"))+"</strong>　("+fmt(m.get("delta_line_previous"),sign=True)+")"))
            if m.get("delta_devig_raw_slot1") is not None:
                parts.append(p("<span style='color:#526479;'>原始水位槽位1 去水概率变化 "+
                               fmt(float(m["delta_devig_raw_slot1"])*100,sign=True)+" 个百分点</span>"))
        parts.append(model_line(pmap.get(gid)))
        subtitle=(txt(g.get("league"))+" · "+txt(g.get("display_clock"))+" · "+
                  txt(g.get("status"))+(" · 临场" if gid in final_ids else ""))
        parts.append(p("<strong>模型与盘口结合判断：方向未核验，NO_BET</strong>"))
        body.append(section(txt(g.get("home_team"))+" vs "+txt(g.get("away_team")),subtitle,"".join(parts)))
    body.append(footer())
    return "NBA/CBA 盘口波动｜"+str(target),"".join(body),len(significant)

class PushPlusSendError(RuntimeError):
    def __init__(self,message,details):
        super().__init__(message)
        self.details=details


def parse_response(status,raw,redactions=()):
    if status!=200:raise RuntimeError("PUSHPLUS_HTTP_NOT_200")
    try:obj=json.loads(raw.decode("utf-8"))
    except (ValueError,UnicodeDecodeError) as exc:raise RuntimeError("PUSHPLUS_RESPONSE_NOT_JSON") from exc
    if not isinstance(obj,dict):raise RuntimeError("PUSHPLUS_RESPONSE_NOT_OBJECT")
    if obj.get("code")!=200:
        message=str(obj.get("msg") or obj.get("message") or "NO_PROVIDER_MESSAGE")
        for value in redactions:
            if value:message=message.replace(value,"[REDACTED]")
        message=re.sub(r"https?://\S+|[A-Za-z0-9_-]{24,}","[REDACTED]",message)
        message=" ".join(message.split())[:160]
        raise PushPlusSendError("PUSHPLUS_API_REJECTED_CODE_"+str(obj.get("code"))+" "+message,
            {"state":"SEND_FAILED","http_status":status,"api_code":obj.get("code"),
             "provider_message":message,"response_sha256":hashlib.sha256(raw).hexdigest()})
    return {"state":"API_ACCEPTED_NOT_DEVICE_CONFIRMED","http_status":status,"api_code":200,
            "accepted_at_utc":datetime.now(timezone.utc).isoformat(),
            "message_id":str(obj.get("data",""))[:100] if obj.get("data") is not None else None}

def send(payload,token,*,transport=None):
    if not token:raise RuntimeError("PUSHPLUS_TOKEN_NOT_CONFIGURED")
    data=json.dumps({"token":token,"title":payload["title"],
                     "content":payload["html"],"template":TEMPLATE,
                     "channel":"wechat"},ensure_ascii=False).encode("utf-8")
    if len(data)>MAX_BYTES:raise ValueError("PUSHPLUS_PAYLOAD_TOO_LARGE")
    metadata={"requested_at_utc":datetime.now(timezone.utc).isoformat(),"request_bytes":len(data),
        "content_chars":len(payload["html"]),"title_chars":len(payload["title"]),
        "content_sha256":hashlib.sha256(payload["html"].encode()).hexdigest(),"channel":"wechat",
        "execution_backend":os.getenv("SPORTS_EXECUTION_BACKEND","github_actions"),
        "execution_id":os.getenv("SPORTS_EXECUTION_ID",os.getenv("GITHUB_RUN_ID",""))}
    req=urllib.request.Request(ENDPOINT,data=data,headers={
        "Content-Type":"application/json; charset=utf-8","Accept":"application/json"
    },method="POST")
    try:
        with (transport or urllib.request.urlopen)(req,timeout=18) as res:
            raw=res.read(8192)
            return {**metadata,**parse_response(res.status,raw,(token,))}
    except PushPlusSendError as exc:
        exc.details.update(metadata)
        raise
    except urllib.error.HTTPError as exc:
        raise PushPlusSendError("PUSHPLUS_HTTP_ERROR_"+str(exc.code),
            {**metadata,"state":"SEND_FAILED","http_status":exc.code}) from None
    except (urllib.error.URLError, TimeoutError):
        raise PushPlusSendError("PUSHPLUS_NETWORK_FAILURE",
            {**metadata,"state":"SEND_OUTCOME_UNKNOWN","failure_type":"NETWORK_OR_TIMEOUT"}) from None

def save_status(path,obj):
    path=Path(path)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

def main():
    a=argparse.ArgumentParser()
    a.add_argument("--mode",choices=("three","hourly","smoke"),required=True)
    a.add_argument("--joined")
    a.add_argument("--movement")
    a.add_argument("--window")
    a.add_argument("--model")
    a.add_argument("--dynamic")
    a.add_argument("--top10")
    a.add_argument("--verdict")
    a.add_argument("--jingcai")
    a.add_argument("--sop")
    a.add_argument("--five")
    a.add_argument("--priority-focus",help="Mandatory separate 21:30/06:30 model focus artifact")
    a.add_argument("--overnight-audit",help="6-slot silent overnight capture/analysis digest; 06:30 only")
    a.add_argument("--preview",default="pushplus_mobile_preview.html")
    a.add_argument("--status",default="pushplus_status.json")
    a.add_argument("--send",action="store_true")
    a.add_argument("--require-token",action="store_true")
    a.add_argument("--require-delivery",action="store_true",help="Fail unless PushPlus accepted this scheduled report")
    a.add_argument("--self-test",action="store_true")
    args=a.parse_args()
    if args.self_test:return selftest()
    if args.mode=="smoke":
        title="NBA 自动化通知链路测试"
        html=header("PushPlus 通知测试","2026-10-30","仅此一次，不是比赛预测")+p("如果你看到这条消息，说明 GitHub 已成功调用 PushPlus API。")+"<p>此消息不代表每场比赛模型已验证。</p>"
        count=1
    elif args.mode=="three":
        joined=read(args.joined)
        if args.dynamic:
            movement=read(args.movement)
            by_move={str(x.get("game_id")):x for x in movement.get("games",[])}
            by_review={str(x.get("game_id")):x for x in read(args.dynamic).get("games",[])}
            rows=[]
            for g in joined.get("nba_cba_games",[]):
                gid=str(g.get("game_id"))
                row=by_move.get(gid)
                if row is None:
                    raise RuntimeError("MISSING_DYNAMIC_SNAPSHOT_FOR_GAME_"+gid)
                # Movement snapshots may omit the verified fixture timestamp.
                # Preserve the current 007/official joined fixture identity and
                # time instead of treating an already verified tip as unknown.
                rows.append({**row,
                             "game_id":gid,
                             "home_team":g.get("home_team"),
                             "away_team":g.get("away_team"),
                             "start_time_beijing":g.get("start_time_beijing"),
                             "dynamic_review":by_review.get(gid)})
                if not rows[-1]["dynamic_review"]:
                    raise RuntimeError("MISSING_DYNAMIC_ANALYSIS_FOR_GAME_"+gid)
        else:
            rows=from_three(joined,read(args.model),read(args.movement))
        model={str(x.get("game_id")):x for x in read(args.model).get("games",[])}
        count=len(rows)
        title=report_title(joined.get("requested_display_date","未知"))
        html="" if args.five else render_compact(rows,model,title,joined.get("requested_display_date","未知"),"three",official_fixtures=joined.get("upcoming_nba_games"))
    else:
        movement=read(args.movement)
        dynamic={str(g.get("game_id")):g for g in read(args.dynamic).get("games",[])}
        for row in movement.get("games",[]):
            row["dynamic_review"]=dynamic.get(str(row.get("game_id")))
        window=read(args.window)
        model={str(x.get("game_id")):x for x in read(args.model).get("games",[])}
        ids={str(x.get("game_id")) for x in window.get("nba_cba_games",[])}
        # Hourly scheduled snapshots must include every verified game, not just movers.
        # Keep dynamic findings visible for each game; never report success with zero
        # selections when the full market board actually contains games.
        rows=list(movement.get("games",[]))
        count=len(rows)
        title=report_title(movement.get("target_date","未知"))
        html="" if args.five else render_compact(rows,model,title,movement.get("target_date","未知"),"hourly",official_fixtures=window.get("upcoming_nba_games"))
    if args.mode!="smoke" and args.send and not args.five:
        raise RuntimeError("COMPACT_FIVE_MARKET_SOURCE_REQUIRED_NO_LONG_FALLBACK")
    if (args.top10 or args.verdict or args.jingcai or args.sop or args.five) and args.mode!="smoke":
        multi=read(args.top10)
        top={str(x.get("game_id")):x for x in multi.get("games",[])}
        verdict={str(x.get("game_id")):x for x in read(args.verdict).get("games",[])}
        jingcai=read(args.jingcai)
        jc_rows={str(x.get("game_id")):x for x in jingcai.get("games",[])}
        shadow_rows={str(x.get("game_id")):x for x in (jingcai.get("jc_007_public_odds_shadow") or {}).get("games",[])}
        jc_identity=(jingcai.get("jc_007_match_numbers") or {}).get("games") or {}
        sop_doc=read(args.sop) if args.sop else {}
        sop_rows={str(x.get("game_id")):x for x in sop_doc.get("games",[])}
        five_doc=read(args.five) if args.five else {}
        five_rows={str(x.get("game_id")):x for x in five_doc.get("games",[])}
        for row in rows:
            if args.sop and str(row.get("game_id")) not in sop_rows:
                raise RuntimeError("SOP_MISSING_GAME_"+str(row.get("game_id")))
            row["analysis_sop"]=sop_rows.get(str(row.get("game_id")))
            if args.five and str(row.get("game_id")) not in five_rows:
                raise RuntimeError("FIVE_MARKET_FORECAST_MISSING_GAME_"+str(row.get("game_id")))
            attach_five_market_fields(row, five_rows.get(str(row.get("game_id"))))
            row["top10_comparison"]=top.get(str(row.get("game_id")))
            row["two_market_verdict"]=verdict.get(str(row.get("game_id")))
            row["jingcai_markets"]=jc_rows.get(str(row.get("game_id")))
            row["jc_007_price_shadow"]=shadow_rows.get(str(row.get("game_id")))
            row["jingcai_source_status"]=jingcai.get("status")
            identity=jc_identity.get(str(row.get("game_id"))) or {}
            # A verified source label or explicit, strictly game-locked user
            # number can be DISPLAYED. Neither modifies market orientation.
            number_ok=identity.get("status") in ("VERIFIED_JC_NUMBER","USER_CONFIRMED_JC_NUMBER")
            row["jc_match_label"]=identity.get("label") if number_ok else None
            row["jc_match_no"]=identity.get("match_no") if number_ok else None
            row["jc_match_identity_status"]=identity.get("status","UNVERIFIED")
        focus=read(args.priority_focus) if args.priority_focus else None
        if focus is not None and (args.mode!="three" or focus.get("slot") not in ("2130","0630")):
            raise RuntimeError("INVALID_PRIORITY_FOCUS_REPORT")
        html=render_compact(rows,model,title,joined.get("requested_display_date") if args.mode=="three" else movement.get("target_date"),args.mode,
            snapshot_utc=(joined if args.mode=="three" else movement).get("captured_at_utc"),
            official_fixtures=(joined if args.mode=="three" else window).get("upcoming_nba_games"))
    if args.overnight_audit:
        if args.mode!="three" or not args.priority_focus or focus.get("slot")!="0630":
            raise RuntimeError("OVERNIGHT_AUDIT_ONLY_FOR_0630")
        from html import escape as esc
        audit=read(args.overnight_audit)
        expected=("0030","0130","0230","0330","0430","0530")
        if audit.get("expected")!=6 or audit.get("target_date")!=joined.get("requested_display_date"):
            raise RuntimeError("OVERNIGHT_AUDIT_WRONG_COHORT")
        complete={x["slot"] for x in audit.get("completed_slots",[])}
        miss={x["slot"] for x in audit.get("missing",[])}
        if complete|miss!=set(expected) or complete&miss or audit.get("completed")!=len(complete):
            raise RuntimeError("OVERNIGHT_SIX_AUDIT_INCOMPLETE_OR_INVALID")
        labels="　".join(x[:2]+":"+x[2:]+" "+("✓" if x in complete else "缺") for x in expected)
        misses="；".join(x["slot"][:2]+":"+x["slot"][2:]+" "+x["reason"] for x in audit["missing"])
        notice=("<div style='font-size:12px;padding:9px 12px;margin:7px 0;border:1px solid #e3e8ee;border-radius:8px;'>"
            "<b>凌晨六次抓取＋分析："+str(audit["completed"])+"/6</b><div>"+esc(labels)+"</div>"
            +(("<div style='color:#97531b;'>缺失说明："+esc(misses)+"</div>") if misses else "")
            +"<div>已开赛比赛不重新生成赛前判断；本报告只给尚未开赛比赛更新方向。</div></div>")
        html=notice+html
    if args.mode!="smoke" and args.send:
        target_date = joined.get("requested_display_date") if args.mode=="three" else movement.get("target_date")
        if (report_title(target_date) not in html or ">竞彩</div>" not in html
                or ">皇冠</div>" not in html or "玩法" in html or "ID3" in html):
            raise RuntimeError("COMPACT_RENDER_INCOMPLETE_OR_LEGACY_LABELS_NO_FALLBACK")
    html="<div style='"+style()+"max-width:560px;margin:0 auto;'>"+html+"</div>"
    Path(args.preview).write_text(html,encoding="utf-8")
    state={"mode":args.mode,"games_considered":count,"template":"html","preview":args.preview}
    if args.five:
        from nba_delivery_contract import content_quality
        state["content_quality"]=content_quality(five_doc)
    if count==0:
        state.update(state="SKIPPED_NO_RELEVANT_GAMES")
    elif not args.send:
        state.update(state="DRY_RUN_NOT_SENT")
    elif not os.environ.get("PUSHPLUS_TOKEN",""):
        state.update(state="NOT_CONFIGURED_NO_TOKEN")
        print("::warning::PUSHPLUS_NOT_CONFIGURED",flush=True)
        if args.require_token:
            save_status(args.status,state)
            raise RuntimeError("PUSHPLUS_TOKEN_NOT_CONFIGURED")
    else:
        try:
            state.update(send({"title":title,"html":html},os.environ["PUSHPLUS_TOKEN"]))
            state["accepted_at_utc"]=datetime.now(timezone.utc).isoformat()
        except Exception as exc:
            state.update(state="SEND_FAILED",reason=str(exc)[:120])
            if isinstance(exc,PushPlusSendError):state.update(exc.details)
            save_status(args.status,state)
            raise
    save_status(args.status,state)
    print("PUSHPLUS_DELIVERY_STATE",state["state"],"GAMES",count)
    if args.require_delivery and state["state"]!="API_ACCEPTED_NOT_DEVICE_CONFIRMED":
        raise RuntimeError("PUSHPLUS_REQUIRED_DELIVERY_NOT_ACCEPTED_"+state["state"])

def selftest():
    board={"requested_display_date":"2026-10-31","nba_cba_games":[{
        "game_id":"7","league":"NBA","home_team":"<img src=x onerror=x>","away_team":"客队",
        "display_clock":"07:00","markets":{"full_spread":{"opening":{"line":-3.5},"current":{"line":-4.5}},
                                       "full_total":{"opening":{"line":219.5},"current":{"line":221.5}}}}]}
    name,html,count=three_report(board,{},{});assert count==1
    assert "&lt;img" in html and "<img src=x" not in html
    assert "NO_BET" in html and "219.5" in html
    sample={"target_date":"2026-10-31","games":[{"game_id":"7","league":"NBA",
        "home_team":"主队","away_team":"客队","display_clock":"07:00","status":"LINE_MOVE",
        "markets":{"full_spread":{"previous":{"line":-3.5},"current":{"line":-4.5},"delta_line_previous":-1.0},
                   "full_total":{"previous":{"line":220.5},"current":{"line":223.0},"delta_line_previous":2.5}}}]}
    _,html,count=hourly_report(sample,{},{});assert count==1 and "223.0" in html
    assert parse_response(200,b'{"code":200,"msg":"success","data":"abc"}')["state"]=="API_ACCEPTED_NOT_DEVICE_CONFIRMED"
    # Injury review lives in the frozen five-market forecast. It must be
    # propagated to the compact renderer rather than silently defaulting to
    # "待核" after an official PDF was successfully matched.
    from pushplus_five_compact import render_compact, report_title
    injury_forecast={"final_signal_status":"PROVISIONAL_INJURY_UNADJUSTED",
        "injury_review":{"official_source_verified":True,"quality":"PUBLISHED_AFFECTED"},
        "markets":{}}
    injury_row=attach_five_market_fields({
        "game_id":"7","home_team":"主队","away_team":"客队",
        "start_time_beijing":"2026-10-31T08:00:00+08:00"},injury_forecast)
    injury_html=render_compact([injury_row],{},report_title("2026-10-31"),
        "2026-10-31","three",official_fixtures=[{"utc_tip":"2026-10-31T00:00:00Z"}])
    assert "已核，尚未纳入模型（临时）" in injury_html
    assert "待核（临时判断）" not in injury_html
    injury_row=attach_five_market_fields(injury_row,{
        "final_signal_status":"PROVISIONAL_INJURY_UNVERIFIED","markets":{}})
    pending_html=render_compact([injury_row],{},report_title("2026-10-31"),
        "2026-10-31","three",official_fixtures=[{"utc_tip":"2026-10-31T00:00:00Z"}])
    assert "待核（临时判断）" in pending_html
    for status,body in ((200,b'{"code":500,"msg":"oops"}'),(500,b'{"code":200}'),(200,b'not json')):
        try:parse_response(status,body);raise AssertionError("WRONG_RESPONSE_ACCEPTED")
        except RuntimeError:pass
    assert not any(w in html.lower() for w in ("token","api_key"))
    from pushplus_mobile_v2 import self_test as v2_test
    v2_test()
    print("PUSHPLUS_IPHONE_FORMAT_AND_RESPONSE_SELF_TEST_PASS")

if __name__=="__main__":main()
