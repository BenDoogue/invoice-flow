"""Small HTML/CSS building blocks so every page shares one visual language."""
from __future__ import annotations

import html
import json
import re

import streamlit as st

# One palette, used everywhere (pills, charts, banners).
GREEN, AMBER, RED, SLATE, BLUE, TEAL = "#15803D", "#B45309", "#B91C1C", "#475569", "#1D4ED8", "#0F766E"
TONES = {
    "green": (GREEN, "#DCFCE7"), "amber": (AMBER, "#FEF3C7"), "red": (RED, "#FEE2E2"),
    "slate": (SLATE, "#E2E8F0"), "blue": (BLUE, "#DBEAFE"), "teal": (TEAL, "#CCFBF1"),
}
STATUS = {
    "received": ("Received", "blue", "🔵"), "classified": ("Processing", "blue", "🔵"),
    "extracted": ("Processing", "blue", "🔵"), "validated": ("Processing", "blue", "🔵"),
    "needs_review": ("Needs review", "amber", "🟡"), "escalated": ("Escalated", "red", "🔴"),
    "on_hold": ("Waiting on supplier", "amber", "🟠"), "approved": ("Approved", "green", "🟢"),
    "posted": ("Posted", "green", "🟢"), "rejected": ("Rejected", "slate", "⚪"),
    "archived": ("Archived", "slate", "⚪"), "error": ("Error", "red", "🔴"),
}
ROUTE = {
    "auto_approve": ("Auto-approved", "green"), "needs_review": ("Needs review", "amber"),
    "escalate": ("Escalated", "red"), "reject": ("Rejected", "slate"), "archive": ("Archived", "slate"),
}
ROUTE_COLORS = {"Auto-approved": GREEN, "Needs review": "#D97706", "Escalated": RED, "Rejected": "#64748B",
                "Archived": "#94A3B8"}
CHECK_ICON = {"pass": ("✓", GREEN, "#DCFCE7"), "warn": ("!", AMBER, "#FEF3C7"),
              "fail": ("✕", RED, "#FEE2E2"), "skip": ("–", "#94A3B8", "#F1F5F9")}
ACTOR = {"system": ("⚙", "System", SLATE), "llm": ("✦", "AI model", "#7C3AED"), "human": ("●", "Person", TEAL)}

CSS = """
<style>
.block-container {padding-top: 2.2rem; padding-bottom: 3rem; max-width: 1320px;}
h1, h2, h3 {letter-spacing: -0.01em;}
[data-testid="stSidebar"] [data-testid="stSidebarNavLink"] span {font-weight: 500;}
.kf-head {display:flex; align-items:flex-end; justify-content:space-between; gap:1rem; margin-bottom:1.1rem;}
.kf-head h1 {font-size: 1.75rem; margin: 0; padding: 0; font-weight: 700; color:#14213D;}
.kf-head p {margin: .2rem 0 0; color: #5B6575; font-size: .98rem;}
.kf-card {background:#fff; border:1px solid #E3E7EC; border-radius:14px; padding:1.05rem 1.2rem;
          box-shadow: 0 1px 2px rgba(16,24,40,.04);}
.kf-card h4 {margin:0 0 .6rem; font-size:.78rem; text-transform:uppercase; letter-spacing:.06em; color:#64748B;
             font-weight:700;}
.kf-kpis {display:grid; grid-template-columns: repeat(6, minmax(0,1fr)); gap:.8rem; margin:.2rem 0 1.1rem;}
.kf-kpi {background:#fff; border:1px solid #E3E7EC; border-radius:14px; padding:.85rem 1rem; position:relative;
         overflow:hidden;}
.kf-kpi::before {content:""; position:absolute; left:0; top:0; bottom:0; width:4px; background:var(--accent,#0F766E);}
.kf-kpi .lbl {font-size:.78rem; color:#64748B; font-weight:600;}
.kf-kpi .val {font-size:1.55rem; font-weight:700; color:#14213D; line-height:1.25; margin-top:.15rem;}
.kf-kpi .sub {font-size:.76rem; color:#8A94A6; margin-top:.1rem;}
.kf-pill {display:inline-flex; align-items:center; gap:.35rem; padding:.16rem .6rem; border-radius:999px;
          font-size:.76rem; font-weight:650; white-space:nowrap; line-height:1.4;}
.kf-pill::before {content:""; width:.45rem; height:.45rem; border-radius:50%; background:currentColor;}
.kf-flow {display:flex; align-items:stretch; gap:.4rem; margin:.3rem 0 1.2rem; flex-wrap:nowrap;}
.kf-step {flex:1; background:#fff; border:1px solid #E3E7EC; border-radius:12px; padding:.7rem .85rem; min-width:0;}
.kf-step .n {font-size:1.35rem; font-weight:700; color:#14213D;}
.kf-step .t {font-size:.8rem; font-weight:650; color:#14213D;}
.kf-step .d {font-size:.74rem; color:#64748B; margin-top:.1rem;}
.kf-step .who {font-size:.68rem; font-weight:700; letter-spacing:.05em; text-transform:uppercase; margin-bottom:.25rem;}
.kf-arrow {display:flex; align-items:center; color:#A0AEC0; font-size:1.1rem;}
.kf-banner {border-radius:12px; padding:.85rem 1rem; margin:.2rem 0 1rem; display:flex; gap:.75rem;
            align-items:flex-start; border:1px solid;}
.kf-banner .ic {font-size:1.25rem; line-height:1.2;}
.kf-banner b.t {display:block; margin-bottom:.15rem;}
.kf-banner span {font-size:.9rem;}
.kf-banner-alert {border-width:2px !important; border-left:6px solid #B91C1C !important;}
.kf-banner-alert b.t {font-size:1.1rem; letter-spacing:.04em;}
.kf-checks {display:grid; grid-template-columns: 1fr 1fr; gap:.45rem .9rem;}
.kf-check {display:flex; gap:.6rem; align-items:flex-start; padding:.5rem .6rem; border-radius:10px;
           background:#FAFBFC; border:1px solid #EEF1F4;}
.kf-check .ic {flex:none; width:1.35rem; height:1.35rem; border-radius:50%; display:flex; align-items:center;
               justify-content:center; font-size:.78rem; font-weight:800;}
.kf-check .lb {font-size:.84rem; font-weight:650; color:#14213D;}
.kf-check .ms {font-size:.78rem; color:#5B6575; margin-top:.05rem;}
.kf-doc {background:#fff; border:1px solid #E3E7EC; border-radius:12px; padding:.9rem 1rem; max-height:520px;
         overflow:auto; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size:.78rem;
         line-height:1.5; white-space:pre-wrap; color:#1F2937;}
.kf-doc .meta {font-family: inherit; color:#64748B; border-bottom:1px dashed #E3E7EC; padding-bottom:.5rem;
               margin-bottom:.5rem; display:block;}
mark.kf-inj {background:#FEE2E2; color:#991B1B; padding:0 .15rem; border-radius:3px; font-weight:700;}
mark.kf-bank {background:#FEF3C7; color:#92400E; padding:0 .15rem; border-radius:3px; font-weight:700;}
.kf-tl {position:relative; margin:.2rem 0 0 .35rem; padding-left:1.1rem; border-left:2px solid #E3E7EC;}
.kf-tl .ev {position:relative; margin-bottom:.75rem;}
.kf-tl .dot {position:absolute; left:-1.62rem; top:.05rem; width:1.05rem; height:1.05rem; border-radius:50%;
             display:flex; align-items:center; justify-content:center; font-size:.6rem; color:#fff;}
.kf-tl .t {font-size:.84rem; font-weight:650; color:#14213D;}
.kf-tl .m {font-size:.76rem; color:#64748B;}
.kf-big {font-size:1.9rem; font-weight:750; color:#14213D; line-height:1.1;}
.kf-muted {color:#64748B; font-size:.86rem;}
.kf-diff {font-size:.84rem; background:#F0FDFA; border:1px solid #99F6E4; border-radius:10px; padding:.6rem .8rem;}
.kf-diff code {background:transparent; color:#0F766E;}
.kf-attn {display:flex; justify-content:space-between; align-items:center; gap:.6rem; padding:.55rem 0;
          border-bottom:1px solid #EEF1F4;}
.kf-attn:last-child {border-bottom:none;}
.kf-attn .s {font-weight:650; font-size:.9rem; color:#14213D;}
.kf-attn .r {font-size:.78rem; color:#64748B;}
.kf-attn .a {font-weight:700; font-size:.9rem; white-space:nowrap;}
.kf-hero {background: linear-gradient(135deg, #0E2A33 0%, #0F766E 100%); color:#fff; border-radius:18px;
          padding:1.6rem 1.8rem; margin-bottom:1.1rem;}
.kf-hero h2 {color:#fff; margin:0 0 .35rem; font-size:1.45rem;}
.kf-hero p {color:#CCFBF1; margin:0; font-size:.98rem; max-width:62rem;}
.kf-badge {display:inline-block; padding:.2rem .55rem; border-radius:6px; font-size:.72rem; font-weight:700;
           background:#F2B705; color:#14213D; letter-spacing:.02em;}
/* Review queue: radio options styled as cards */
.st-key-queue [role="radiogroup"] {gap:.45rem; width:100%;}
.st-key-queue [role="radiogroup"] > div {background:#fff; border:1px solid #E3E7EC; border-radius:12px;
          padding:.55rem .75rem .6rem; width:100%; cursor:pointer; transition:border-color .15s, box-shadow .15s;}
.st-key-queue [role="radiogroup"] > div:hover {border-color:#5EEAD4;}
.st-key-queue [role="radiogroup"] > div[data-selected="true"] {border-color:#0F766E; background:#F0FDFA;
          box-shadow:0 0 0 3px rgba(15,118,110,.12);}
.st-key-queue [data-testid="stRadioOption"] {width:100%; margin:0;}
.st-key-queue [data-testid="stRadioOption"] > div > div:first-child {display:none;}
.st-key-queue [data-testid="stRadioOption"] p {font-size:.88rem; line-height:1.35;}
.st-key-queue [data-testid="stRadioCaption"] {padding-left:0; margin-left:0; margin-top:.1rem;}
.st-key-queue [data-testid="stRadioCaption"] p {font-size:.76rem; color:#64748B;}
@media (max-width: 900px) {
  .kf-kpis {grid-template-columns: repeat(2, minmax(0,1fr)) !important;}
  .kf-flow {flex-direction:column;}
  .kf-arrow {display:none;}
  .kf-checks {grid-template-columns: 1fr;}
  .kf-head h1 {font-size:1.4rem;}
  .block-container {padding-top: 4rem;}
}
</style>
"""


def inject_css() -> None:
    st.html(CSS)


def esc(s) -> str:
    return html.escape("" if s is None else str(s))


def money(v, dp: int = 2) -> str:
    if v is None:
        return "—"
    v = float(v)
    sign = "-" if v < 0 else ""
    return f"{sign}${abs(v):,.{dp}f}"


def pill(label: str, tone: str) -> str:
    fg, bg = TONES[tone]
    return f'<span class="kf-pill" style="color:{fg};background:{bg}">{esc(label)}</span>'


def status_pill(status: str) -> str:
    label, tone, _ = STATUS.get(status, (status, "slate", "⚪"))
    return pill(label, tone)


def status_text(status: str) -> str:
    label, _, dot = STATUS.get(status, (status, "slate", "⚪"))
    return f"{dot} {label}"


def header(title: str, subtitle: str = "", right_html: str = "") -> None:
    st.html(f'<div class="kf-head"><div><h1>{esc(title)}</h1><p>{esc(subtitle)}</p></div>'
            f'<div>{right_html}</div></div>')


def kpis(items: list[tuple[str, str, str, str]]) -> None:
    """items: (label, value, sub, accent colour)."""
    cells = "".join(
        f'<div class="kf-kpi" style="--accent:{a}"><div class="lbl">{esc(l)}</div>'
        f'<div class="val">{esc(v)}</div><div class="sub">{esc(s)}</div></div>' for l, v, s, a in items)
    st.html(f'<div class="kf-kpis" style="grid-template-columns:repeat({len(items)},minmax(0,1fr))">{cells}</div>')


def flow(steps: list[tuple[str, str, str, str, str]]) -> None:
    """steps: (who, title, number, description, colour)."""
    parts = []
    for i, (who, title, n, desc, color) in enumerate(steps):
        if i:
            parts.append('<div class="kf-arrow">→</div>')
        parts.append(f'<div class="kf-step" style="border-top:3px solid {color}"><div class="who" style="color:{color}">'
                     f'{esc(who)}</div><div class="n">{esc(n)}</div><div class="t">{esc(title)}</div>'
                     f'<div class="d">{esc(desc)}</div></div>')
    st.html(f'<div class="kf-flow">{"".join(parts)}</div>')


def banner(kind: str, title: str, body: str) -> None:
    fg, bg = TONES[{"fraud": "red", "injection": "red", "warn": "amber", "ok": "green", "info": "teal"}[kind]]
    icon = {"fraud": "⚠", "injection": "⛔", "warn": "!", "ok": "✓", "info": "ℹ"}[kind]
    extra = ' kf-banner-alert" role="alert' if kind == "injection" else ""
    st.html(f'<div class="kf-banner{extra}" style="background:{bg};border-color:{fg}33;color:{fg}">'
            f'<div class="ic">{icon}</div><div><b class="t">{esc(title)}</b><span style="color:#374151">{body}</span></div></div>')


def checks_grid(checks) -> None:
    order = {"fail": 0, "warn": 1, "pass": 2, "skip": 3}
    rows = sorted(checks, key=lambda c: order.get(c["outcome"], 9))
    cells = []
    for c in rows:
        icon, fg, bg = CHECK_ICON[c["outcome"]]
        cells.append(f'<div class="kf-check"><div class="ic" style="color:{fg};background:{bg}">{icon}</div>'
                     f'<div><div class="lb">{esc(c["label"])}</div><div class="ms">{esc(c["message"])}</div></div></div>')
    st.html(f'<div class="kf-checks">{"".join(cells)}</div>')


def check_counts(checks) -> str:
    n = {o: sum(1 for c in checks if c["outcome"] == o) for o in ("pass", "warn", "fail")}
    parts = [pill(f"{n['pass']} passed", "green")]
    if n["warn"]:
        parts.append(pill(f"{n['warn']} warning{'s' if n['warn'] > 1 else ''}", "amber"))
    if n["fail"]:
        parts.append(pill(f"{n['fail']} failed", "red"))
    return " ".join(parts)


def highlight_document(text: str, injection: list[str], bank: str | None) -> str:
    out = esc(text)
    for phrase in sorted(set(injection), key=len, reverse=True):
        out = re.sub(re.escape(esc(phrase)), lambda m: f'<mark class="kf-inj">{m.group(0)}</mark>', out, flags=re.I)
    if bank:
        out = out.replace(esc(bank), f'<mark class="kf-bank">{esc(bank)}</mark>')
    return out


EVENT_TEXT = {
    "received": "Email received", "duplicate_file_ignored": "Same file received again - ignored",
    "classified": "Classified", "extracted": "Fields extracted", "schema_validation_failed": "Output failed schema - retrying",
    "retry_failed": "Retry failed", "checks_run": "Rules checked", "posted_to_ledger": "Posted to the ledger",
    "approved": "Approved", "rejected": "Rejected", "info_requested": "Asked the supplier for info",
    "fields_edited": "Fields corrected", "posting_blocked": "Posting blocked",
    "payment_run_released": "Payment run released",
}


def describe_event(ev) -> tuple[str, str]:
    d = json.loads(ev["details_json"]) if ev["details_json"] else {}
    name = ev["event"]
    if name.startswith("routed:"):
        label = ROUTE.get(name.split(":", 1)[1], (name, ""))[0]
        return f"Routed → {label}", d.get("reason", "")
    title = EVENT_TEXT.get(name, name.replace("_", " ").capitalize())
    if name == "classified":
        return f"Classified as {d.get('doc_type', '').replace('_', ' ')}", f"{d.get('confidence', 0):.0%} confidence · {d.get('reason', '')}"
    if name == "extracted":
        return title, f"{d.get('supplier')} · {d.get('invoice_number')} · ${float(d.get('total', 0)):,.2f}"
    if name == "checks_run":
        summary = f"{d.get('pass', 0)} passed · {d.get('warn', 0)} warnings · {d.get('fail', 0)} failed"
        return title, f"{summary} · {d['injection_alert']}" if d.get("injection_alert") else summary
    if name == "received":
        return title, f"{d.get('filename')} · {d.get('chars')} characters"
    if name == "posted_to_ledger":
        pay = f" · pays master account {d['pay_to']}" if d.get("pay_to") else ""
        return title, f"${float(d.get('total', 0)):,.2f}{pay}"
    if name in ("approved", "rejected", "info_requested"):
        extra = d.get("note") or d.get("reason") or d.get("message") or ""
        return f"{title} by {d.get('reviewer', '')}", extra
    if name == "fields_edited":
        return title, ", ".join(d.get("edits", {}).keys())
    return title, ", ".join(f"{k}={v}" for k, v in d.items() if v not in (None, "", []))[:160]


def timeline(events) -> None:
    items = []
    for ev in events:
        icon, _, color = ACTOR.get(ev["actor"], ("•", "", SLATE))
        title, msg = describe_event(ev)
        items.append(f'<div class="ev"><div class="dot" style="background:{color}">{icon}</div>'
                     f'<div class="t">{esc(title)}</div><div class="m">{esc(ev["ts"][11:19])} · '
                     f'{esc(ACTOR.get(ev["actor"], ("", ev["actor"], ""))[1])}'
                     f'{" · " + esc(msg) if msg else ""}</div></div>')
    st.html(f'<div class="kf-tl">{"".join(items)}</div>')
