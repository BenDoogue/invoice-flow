from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parent.parent / "app.py")


def test_app_boots_without_exceptions(tmp_path, monkeypatch):
    monkeypatch.setenv("INVOICEFLOW_DB", str(tmp_path / "ui.db"))
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception


def _walk(node, out):
    """Depth-first list of (type, text) for every rendered element, in page order."""
    for child in getattr(node, "children", {}).values():
        proto = getattr(child, "proto", None)
        text = ""
        if proto is not None:
            text = next((getattr(proto, a) for a in ("body", "label")
                         if isinstance(getattr(proto, a, None), str)), "")
        out.append((getattr(child, "type", ""), text))
        _walk(child, out)
    return out


def _open_review(at, doc_id):
    from streamlit.runtime.pages_manager import calc_hash

    at._page_hash = calc_hash("review")  # st.navigation pages are callables, so switch by url_path hash
    at.run()
    at.radio(key="queue").set_value(doc_id).run()
    assert not at.exception


def test_injection_banner_renders_above_approve_on_review_page(tmp_path, monkeypatch):
    monkeypatch.setenv("INVOICEFLOW_DB", str(tmp_path / "ui.db"))
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    at = AppTest.from_file(APP, default_timeout=60).run()
    at.button(key=next(b.key for b in at.button if b.label == "Process inbox")).click().run()

    _open_review(at, 9)  # 09_canterbury_cups_injection.eml
    elements = _walk(at.main, [])
    banner = next(i for i, (_, t) in enumerate(elements) if "PROMPT INJECTION DETECTED" in t)
    approve = next(i for i, (kind, t) in enumerate(elements) if kind == "button" and t.startswith("Approve"))
    assert 'role="alert"' in elements[banner][1] and "#B91C1C" in elements[banner][1]
    assert "tried to mark invoice as pre-approved" in elements[banner][1]
    assert "tried to schedule payment today" in elements[banner][1]
    assert banner < approve

    _open_review(at, 8)  # Te Aro Tea: bank-change fraud, no injection
    assert not any("PROMPT INJECTION DETECTED" in t for _, t in _walk(at.main, []))
