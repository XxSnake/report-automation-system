"""项目列表按报告类型分标签：筛选、计数、记住上次的标签、新建时默认选当前类型。"""

from __future__ import annotations

from reportgen.report_types.pile_low_strain import models as pile_models
from reportgen.report_types.pile_static_load import models as static_models
from reportgen.web.home import TYPE_COOKIE

from .test_app import client, dirs  # noqa: F401（pytest 夹具）


def make(client, report_type: str) -> str:
    r = client.post("/new", data={"report_type": report_type})
    assert r.status_code == 303
    return r.headers["location"].split("/")[2]


def test_no_projects_no_tabs(client):
    html = client.get("/").text
    assert "还没有项目" in html and "type-tabs" not in html


def test_tabs_filter_count_and_remember(client):
    indoor = make(client, "indoor_air")
    pile1, pile2 = make(client, "pile_low_strain"), make(client, "pile_low_strain")

    # 默认“全部”：各类一起列出，有“报告类型”一列；标签上显示各类的项目数
    html = client.get("/").text
    assert all(i in html for i in (indoor, pile1, pile2))
    assert "<th>报告类型</th>" in html
    assert '全部 <span class="count">3</span>' in html
    assert f'{pile_models.REPORT_TYPE_NAME} <span class="count">2</span>' in html
    assert f'{static_models.REPORT_TYPE_NAME} <span class="count">0</span>' in html

    # 选“基桩低应变”：只列这一类，不再有“报告类型”一列，新建项目默认选这一类
    r = client.get("/?type=pile_low_strain")
    assert r.cookies.get(TYPE_COOKIE) == "pile_low_strain"
    html = r.text
    assert pile1 in html and pile2 in html and indoor not in html
    assert "<th>报告类型</th>" not in html
    assert 'value="pile_low_strain" selected' in html

    # 从别的页面回到项目列表、删除项目后，仍是上次选的标签
    assert indoor not in client.get("/").text
    r = client.post(f"/pile-low-strain/{pile2}/delete")
    html = client.get(r.headers["location"]).text
    assert "已删除项目" in html and pile1 in html and pile2 not in html and indoor not in html

    # 回到“全部”
    assert indoor in client.get("/?type=all").text
    assert indoor in client.get("/").text


def test_empty_type_and_unknown_type(client):
    indoor = make(client, "indoor_air")
    html = client.get("/?type=pile_static_load").text
    assert f"还没有{static_models.REPORT_TYPE_NAME}项目" in html and indoor not in html
    assert 'value="pile_static_load" selected' in html

    r = client.get("/?type=unknown")  # 不认识的类型按“全部”
    assert indoor in r.text and r.cookies.get(TYPE_COOKIE) == "all"
