"""CLI 配置子命令测试: config / config-set."""

import os

import pytest
import yaml

from shuimu.cli import main

def run_full(capsys, db, *argv):
    """执行 CLI 并返回 (退出码, stdout, stderr)."""
    code = main(["--db", db, *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.fixture()
def db(tmp_path):
    """每个测试用独立数据库."""
    return str(tmp_path / "cli.db")

@pytest.fixture()
def user_config(tmp_path, monkeypatch):
    """隔离用户层配置写入路径."""
    path = str(tmp_path / "user-config.yaml")
    monkeypatch.setattr(
        "shuimu.core.controller.default_user_config_path", lambda: path)
    return path


class TestConfigCommands:
    """config / config-set 子命令."""

    def test_config_prints_effective_yaml(self, capsys, db):
        """config 输出生效配置(逐层合并结果)."""
        code, out, _err = run_full(capsys, db, "config")
        assert code == 0
        assert "week_count" in out
        assert "semester_start" in out

    def test_config_set_writes_user_layer(self, capsys, db, user_config):
        """config-set 写用户层并提示生效."""
        code, out, _err = run_full(
            capsys, db, "config-set", "schedule.week_count", "18")
        assert code == 0 and "已保存" in out
        with open(user_config, encoding="utf-8") as f:
            body = "\n".join(line for line in f.read().splitlines()
                             if not line.startswith("#"))
        doc = yaml.safe_load(body)
        assert doc["schedule"]["week_count"] == 18

    def test_config_set_int_parse(self, capsys, db, user_config):
        """int 键的字符串值被解析(同轮归一化)."""
        code, out, _err = run_full(
            capsys, db, "config-set", "app.font_size", "15")
        assert code == 0 and "已保存" in out
        assert os.path.exists(user_config)

    def test_config_set_rejects_unknown_key(self, capsys, db, user_config):
        """未知键退出 2 且不写盘."""
        code, _out, err = run_full(
            capsys, db, "config-set", "app.title", "x")
        assert code == 2 and "不可配置项" in err
        assert not os.path.exists(user_config)

    def test_config_set_rejects_bad_value(self, capsys, db, user_config):
        """越界值退出 2 且不写盘."""
        code, _out, err = run_full(
            capsys, db, "config-set", "app.font_size", "99")
        assert code == 2 and "9-20" in err
        assert not os.path.exists(user_config)

    def test_config_set_categories_guided_to_gui(
            self, capsys, db, user_config):
        """多值结构(整理类别)提示去 GUI, 退出 2."""
        code, _out, err = run_full(
            capsys, db, "config-set", "organize.categories", "x")
        assert code == 2 and "GUI" in err
        assert not os.path.exists(user_config)
