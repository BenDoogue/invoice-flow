from __future__ import annotations

import json

import streamlit as st

from ui import state
from ui.components import ACTOR, describe_event, header

CHANNEL = {"webhook": "🔗 Webhook", "slack": "💬 Slack", "email": "✉️ Email"}


def render() -> None:
    header("Audit trail", "Every step by the system, the AI model and people - plus every notification sent (or that would be).")
    t1, t2, t3 = st.tabs(["Events", "Outbox", "AI usage"])
    with t1:
        events()
    with t2:
        outbox()
    with t3:
        usage()


def events() -> None:
    docs = state.rows("SELECT doc_id, filename FROM documents ORDER BY doc_id")
    c1, c2 = st.columns([1, 2])
    actors = c1.multiselect("Actor", ["system", "llm", "human"], default=["system", "llm", "human"],
                            format_func=lambda a: f"{ACTOR[a][0]} {ACTOR[a][1]}")
    names = {r["doc_id"]: r["filename"] for r in docs}
    doc = c2.selectbox("Document", [None] + list(names), format_func=lambda i: "All documents" if i is None else names[i])
    sql = "SELECT * FROM audit_log WHERE actor IN ({})".format(",".join("?" * len(actors))) if actors else \
        "SELECT * FROM audit_log WHERE 0"
    params = list(actors)
    if doc is not None:
        sql += " AND doc_id = ?"
        params.append(doc)
    rows = state.rows(sql + " ORDER BY event_id DESC LIMIT 500", tuple(params))
    if not rows:
        st.caption("No events yet.")
        return
    data = []
    for r in rows:
        title, msg = describe_event(r)
        data.append({"Time": r["ts"][5:19], "Document": names.get(r["doc_id"], "—"),
                     "Actor": f"{ACTOR[r['actor']][0]} {ACTOR[r['actor']][1]}", "Stage": r["stage"],
                     "Event": title, "Details": msg})
    st.dataframe(data, hide_index=True, use_container_width=True, height=520,
                 column_config={"Details": st.column_config.TextColumn(width="large")})
    st.caption("The audit log is append-only: the app never updates or deletes rows in it.")


def outbox() -> None:
    rows = state.rows("SELECT * FROM outbox ORDER BY message_id DESC")
    if not rows:
        st.caption("No notifications yet.")
        return
    live = any(r["mode"] == "live" for r in rows)
    st.caption("Stub mode: messages are recorded here instead of being sent. Set WEBHOOK_URL / SLACK_WEBHOOK_URL to send "
               "for real." if not live else "Live integrations configured.")
    data = []
    for r in rows:
        p = json.loads(r["payload_json"])
        summary = p.get("text") or p.get("subject") or f"{p.get('event')} · {p.get('data', {}).get('supplier', '')}"
        data.append({"Time": r["ts"][5:19], "Channel": CHANNEL.get(r["channel"], r["channel"]), "Event": r["event"],
                     "Message": summary.split("\n")[0],
                     "Status": "✅ Sent" if r["delivered"] else ("⚠️ Failed" if r["error"] else "📝 Stub")})
    sel = st.dataframe(data, hide_index=True, use_container_width=True, height=380, on_select="rerun",
                       selection_mode="single-row", key="outbox_table")
    picked = sel.selection.rows if sel and sel.selection else []
    if picked:
        st.markdown("**Payload**")
        st.json(json.loads(rows[picked[0]]["payload_json"]))
    else:
        st.caption("Select a message to see its exact payload.")


def usage() -> None:
    r = state.one("""SELECT COUNT(*) calls, SUM(ok = 0) failed, COALESCE(SUM(input_tokens),0) tin,
                            COALESCE(SUM(output_tokens),0) tout, COALESCE(AVG(duration_ms),0) ms,
                            MAX(provider) provider, MAX(model) model FROM llm_calls""")
    s = state.settings()
    c = st.columns(4)
    c[0].metric("Model calls", r["calls"])
    c[1].metric("Failed / repaired", r["failed"] or 0)
    c[2].metric("Tokens in / out", f"{r['tin']:,} / {r['tout']:,}")
    c[3].metric("Avg latency", f"{r['ms']:.0f} ms")
    if r["provider"] == "mock":
        st.caption("Offline mock mode uses no tokens. With a live provider, token counts come from the API response.")
    if s.price_in is not None and s.price_out is not None:
        cost = r["tin"] / 1e6 * s.price_in + r["tout"] / 1e6 * s.price_out
        st.metric("Estimated cost (your prices)", f"${cost:,.4f}")
    else:
        st.caption("Cost isn't shown unless you set LLM_PRICE_IN and LLM_PRICE_OUT (USD per 1M tokens) - "
                   "no guessed prices.")
    calls = state.df("SELECT ts, doc_id, task, provider, model, attempt, ok, input_tokens, output_tokens, duration_ms, error"
                     " FROM llm_calls ORDER BY call_id DESC")
    st.dataframe(calls, hide_index=True, use_container_width=True, height=300)
