import importlib.util
from pathlib import Path

import pytest


def load_build():
    path = Path(__file__).resolve().parents[1] / "tools" / "build.py"
    spec = importlib.util.spec_from_file_location("codex_build", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ssl_data_args_bundles_codex_rejected_cas(tmp_path):
    build = load_build()
    ssl_file = tmp_path / "ssl.py"
    pem = tmp_path / "codex-rejected-cas.pem"
    ssl_file.write_text("load_verify_locations('codex-rejected-cas.pem')\n", encoding="utf8")
    pem.write_text("-----BEGIN TRUSTED CERTIFICATE-----\n", encoding="utf8")
    args = build.ssl_data_args(ssl_file)
    assert args[0] == "--add-data"
    assert args[1].startswith(str(pem))
    assert args[1].endswith(build.os.pathsep + ".")


def test_ssl_data_args_ignores_standard_python(tmp_path):
    build = load_build()
    ssl_file = tmp_path / "ssl.py"
    ssl_file.write_text("standard ssl module\n", encoding="utf8")
    assert build.ssl_data_args(ssl_file) == []


def test_ssl_data_args_rejects_missing_referenced_ca(tmp_path):
    build = load_build()
    ssl_file = tmp_path / "ssl.py"
    ssl_file.write_text("load_verify_locations('codex-rejected-cas.pem')\n", encoding="utf8")
    with pytest.raises(SystemExit, match="codex-rejected-cas.pem"):
        build.ssl_data_args(ssl_file)


def test_job_reports_missing_certificate_file():
    from codex_desktop.channels import Job

    exc = FileNotFoundError(2, "No such file or directory", "codex-rejected-cas.pem")
    assert Job.reason(exc) == "应用证书文件缺失，请重新安装或更新"
