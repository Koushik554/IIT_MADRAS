import sqlite3
import subprocess

import pytest
from conftest import make_folder

from incident_agent.connectors import ToolError, discover, fingerprint
from incident_agent.connectors.sqlite import connect
from incident_agent.masking import Masker


@pytest.fixture(scope="module")  # shared: nothing here can change it, which is the point
def case(tmp_path_factory):
    folder = make_folder(tmp_path_factory.mktemp("connectors"))
    db = sqlite3.connect(folder / "shop.db")
    db.executescript("CREATE TABLE orders(id INTEGER, customer_email TEXT, day TEXT); INSERT INTO orders VALUES (1,'a@x.com','d1'),(2,NULL,'d2');")
    db.close()
    repo = folder / "service"
    repo.mkdir()
    git = lambda *a: subprocess.run(["git", "-c", "user.name=Ann Lee", "-c", "user.email=ann@x.com", *a], cwd=repo, check=True, capture_output=True)  # noqa: E731
    git("init", "-q")
    (repo / "app.py").write_text("LIMIT = 10\n")
    git("add", ".")
    git("commit", "-qm", "set limit")
    return folder


@pytest.fixture(scope="module")
def tools(case):
    return {t.name: t for t in discover(case, Masker())}


def use(tools, name, **args):
    t = tools[name]
    return t.run(t.args(**args))


def test_discovers_everything_and_changes_nothing(case, tools):
    before = fingerprint(case)
    assert "changes.txt" in use(tools, "list_files") and "shop.db" not in use(tools, "list_files")
    assert "vol-7" in use(tools, "search_files", text="QUOTA")
    assert "2 of 2" in use(tools, "read_file", path="app.log", first_line=2)
    assert "orders | 2" in use(tools, "describe_shop")
    commits = use(tools, "list_repo_commits")
    assert "set limit" in commits and "Ann" not in commits and "[PERSON_1]" in commits
    assert "LIMIT = 10" in use(tools, "read_repo_file", path="app.py")
    assert "app.py:1" in use(tools, "search_repo", text="limit")
    assert fingerprint(case) == before


@pytest.mark.parametrize(
    "sql",
    ["DELETE FROM orders", "DROP TABLE orders", "CREATE TABLE x(a)", "PRAGMA query_only=OFF", "ATTACH 'x.db' AS x", "INSERT INTO orders VALUES (1,2,3)",
     "SELECT load_extension('x')", "SELECT customer_email FROM orders", "SELECT customer_email AS id FROM orders", "SELECT * FROM orders",
     "WITH o AS (SELECT customer_email e FROM orders) SELECT e FROM o", "SELECT id FROM orders WHERE customer_email LIKE 'a%'"],
)
def test_sql_that_writes_or_reads_personal_data_is_refused(tools, sql):
    with pytest.raises(ToolError):
        use(tools, "query_shop", sql=sql)


def test_personal_column_can_be_profiled_without_values(tools):
    out = use(tools, "profile_shop_column", table="orders", column="customer_email", group_by="day")
    assert "d2 | 1 | 1 | 0" in out and "a@a.aaa" in out and "a@x.com" not in out


def test_runaway_query_is_stopped(tools, monkeypatch):
    monkeypatch.setattr("incident_agent.connectors.sqlite.QUERY_SECONDS", 0.2)
    with pytest.raises(ToolError, match="interrupted"):
        use(tools, "query_shop", sql="WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n) SELECT COUNT(*) FROM n")


def test_database_file_itself_is_read_only(case):
    with pytest.raises(sqlite3.OperationalError):
        connect(case / "shop.db").execute("DELETE FROM orders")


@pytest.mark.parametrize("path", ["../outside.txt", "C:/Windows/win.ini", "/etc/passwd", "shop.db", "service/app.py"])
def test_file_reads_stay_inside(case, tools, path):
    (case.parent / "outside.txt").write_text("x")
    with pytest.raises(ToolError):
        use(tools, "read_file", path=path)


@pytest.mark.parametrize("ref", ["--output=x", "HEAD --all", "a..b", "-p", ""])
def test_git_arguments_cannot_be_smuggled(tools, ref):
    with pytest.raises(ToolError):
        use(tools, "show_repo_commit", commit=ref)
