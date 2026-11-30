import json

import pytest

from reportgen.common.storage import ProjectStore


def _store(root, report_type="demo"):
    return ProjectStore(report_type, lambda p: dict(p), lambda d: dict(d), root)


def test_save_load_list_delete(tmp_path):
    store = _store(tmp_path)
    store.save({"id": "p1", "x": "1.0"})
    assert store.load("p1") == {"id": "p1", "x": "1.0"}
    assert store.list_ids() == ["p1"]
    assert not list(tmp_path.glob("*.tmp"))
    store.delete("p1")
    assert store.list_ids() == []


def test_chinese_saved_readable(tmp_path):
    path = _store(tmp_path).save({"id": "p1", "name": "示例工程"})
    assert "示例工程" in path.read_text(encoding="utf-8")


def test_other_report_type_rejected_and_not_listed(tmp_path):
    _store(tmp_path, "other").save({"id": "p1"})
    store = _store(tmp_path)
    assert store.list_ids() == []
    with pytest.raises(ValueError, match="报告类型"):
        store.load("p1")


def test_unsupported_schema_version(tmp_path):
    (tmp_path / "p1.json").write_text(json.dumps({"report_type": "demo", "schema_version": 99, "data": {}}))
    with pytest.raises(ValueError, match="版本"):
        _store(tmp_path).load("p1")


@pytest.mark.parametrize("bad_id", ["../x", "a/b", "", "x.json"])
def test_unsafe_id_rejected(tmp_path, bad_id):
    with pytest.raises(ValueError):
        _store(tmp_path).save({"id": bad_id})


def test_missing_project(tmp_path):
    with pytest.raises(FileNotFoundError, match="找不到项目"):
        _store(tmp_path).load("nope")
