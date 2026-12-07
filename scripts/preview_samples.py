"""WPS 预览检测用：生成三种报告各一份示例（外加室内空气的原始记录表），全部是示例数据，不含真实信息。

用法（在程序文件夹里）：.venv\\Scripts\\python.exe scripts\\preview_samples.py <输出文件夹>
由 scripts\\wps_preview_check.ps1 调用；样例数据取自 tests/ 下各报告类型的测试工厂。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from reportgen.report_types.indoor_air import calc as ia_calc  # noqa: E402
from reportgen.report_types.indoor_air import render as ia_render  # noqa: E402
from reportgen.report_types.indoor_air import report as ia_report  # noqa: E402
from reportgen.report_types.indoor_air.models import Instrument  # noqa: E402
from reportgen.report_types.pile_low_strain import models as ls_models  # noqa: E402
from reportgen.report_types.pile_low_strain import report as ls_report  # noqa: E402
from reportgen.report_types.pile_static_load import models as sl_models  # noqa: E402
from reportgen.report_types.pile_static_load import report as sl_report  # noqa: E402
from reportgen.common.settings import Settings  # noqa: E402
from tests.indoor_air.factory import make_project as ia_project  # noqa: E402
from tests.pile_low_strain.factory import make_project as ls_project  # noqa: E402
from tests.pile_low_strain.factory import make_settings as ls_settings  # noqa: E402
from tests.pile_static_load.factory import sample_project as sl_project  # noqa: E402
from tests.pile_static_load.factory import sample_settings as sl_settings  # noqa: E402


def indoor_air(out: Path) -> list[Path]:
    settings = Settings(
        company="示例检测公司", company_address="示例省示例市示例路1号", company_address_short="示例市示例路1号",
        company_postcode="000000", company_phone="0000-1111111", company_fax="0000-2222222",
    )
    ia_report.set_report_instruments(settings, sampler="CY-01", balance="TP-02", barometer="QY-03")
    project = ia_project()
    project.info.report_no = "示例-室内空气"
    for key in ("benzene", "toluene", "xylene", "tvoc"):
        project.params[key].instrument = Instrument("GC", "GC-001")
        project.params[key].desorber = Instrument("TD", "TD-001")
    for key in ("formaldehyde", "ammonia"):
        project.params[key].instrument = Instrument("SP", "SP-001")
    project.params["radon"].instrument = Instrument("RN", "RN-001")
    result = ia_calc.calculate(project)
    report = ia_report.write_report(project, result, settings, out).path
    raw = ia_render.write_raw_records(project, result, settings.company, out)
    return [report, raw]


def low_strain(out: Path, work: Path) -> Path:
    project = ls_project(work / "ls", report_no="示例-低应变")
    inputs = ls_models.load_inputs(project, work / "ls")
    return ls_report.write_report(project, inputs, ls_settings(), out, work / "ls").path


def static_load(out: Path, work: Path) -> Path:
    project = sl_project(work / "sl")
    project.info.report_no = "示例-静载"
    inputs = sl_models.load_inputs(project, work / "sl")
    return sl_report.write_report(project, inputs, sl_settings(), out, work / "sl").path


def main() -> None:
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        files = indoor_air(out) + [low_strain(out, work), static_load(out, work)]
    for f in files:
        print(f)


if __name__ == "__main__":
    main()
