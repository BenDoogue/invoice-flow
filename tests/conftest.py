import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from invoiceflow.integrations import Notifier  # noqa: E402
from invoiceflow.llm.mock import MockLLM  # noqa: E402
from invoiceflow.seed import build_database  # noqa: E402
from invoiceflow.workflow import Workflow  # noqa: E402


@pytest.fixture()
def con(tmp_path):
    c = build_database(tmp_path / "t.db")
    yield c
    c.close()


@pytest.fixture()
def wf(con):
    return Workflow(con, llm=MockLLM(), notifier=Notifier(con, []))


@pytest.fixture()
def processed(wf, con):
    wf.process_inbox(ROOT / "sample_inbox")
    return {r["filename"]: r for r in con.execute("SELECT * FROM documents")}
