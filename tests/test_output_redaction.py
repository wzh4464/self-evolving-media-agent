"""回归测试：命令行输出（进 launchd 的 run.log）里不许出现密钥。

2026-09-27 v0.4.0 上线后的第一轮：第 3 阶段把原来被静默吞掉的异常逐个说出来，
其中 TMDB 的 404 带着请求 URL——`...?api_key=<明文>&language=zh-CN`。健康报告与通知邮件
都过了 `notify.redact`，标准输出却没有，于是密钥原样进了 run.log，且每跑一轮再写一次。

所以打码要放在**输出流**这一层，对所有子命令、所有打印路径（print、`_log`、`ctx.log`、
`run` 的时间戳层）一次性生效，而不是指望每个打印点记得自己打码。
"""
from __future__ import annotations

import io
import sys

import pytest

from media_agent import cli, runlog

KEY = "0123456789abcdef0123456789abcdef"
URL = f"https://api.themoviedb.org/3/tv/240411/season/2?api_key={KEY}&language=zh-CN"


def _scrub(s: str) -> str:
    return s.replace(KEY, "***")


def test_redacting_stream_scrubs_whole_lines():
    buf = io.StringIO()
    w = runlog.Redacting(buf, _scrub)
    w.write("TMDB 失败：")          # print 常分两次写：正文、换行
    w.write(URL)
    w.write("\n")
    w.write(f"second {KEY}\nthird")
    w.finish()
    out = buf.getvalue()
    assert KEY not in out
    assert out == "TMDB 失败：" + URL.replace(KEY, "***") + "\nsecond ***\nthird\n"


def test_flush_never_emits_a_partial_line():
    """半行一吐出去就再也遮不回来：凭据的前缀与值被拆成两次写、中间 flush 一下，
    正则就只看得到半截（PR #1 审查意见）。CLI 里没有交互提示，半行攒到换行再写。"""
    buf = io.StringIO()
    w = runlog.Redacting(buf, _scrub)
    w.write(f"prompt {KEY}")
    w.flush()
    assert buf.getvalue() == ""
    w.write(" tail\n")
    assert buf.getvalue() == "prompt *** tail\n"


def test_credential_split_across_a_flush_is_still_scrubbed():
    """没配置过的 token（只能靠 Bearer / URL 模式认）被拆开写、中间还 flush 了。"""
    from media_agent import notify

    class Cfg:
        qbit_pass = ab_pass = tmdb_api_key = llm_key = notify_smtp_pass = ""

    token = "tok_" + "z" * 24
    buf = io.StringIO()
    w = runlog.Redacting(buf, lambda s: notify.redact(Cfg(), s))
    w.write("Authorization: Bearer ")
    w.flush()
    w.write(token + "\n")
    w.write("GET https://example.invalid/x?token=")
    w.flush()
    w.write(token + "&a=1\n")
    w.finish()
    assert token not in buf.getvalue()


def test_short_configured_secret_is_warned_about_not_silently_leaked(monkeypatch, capsys):
    """短于字面遮挡下限的密钥遮不了（会误伤正常文本）：启动时明说，不打印值。"""
    from media_agent import notify

    class Cfg:
        tmdb_api_key = KEY
        qbit_pass = "abc12"                        # 5 位
        ab_pass = llm_key = notify_smtp_pass = ""

    monkeypatch.setattr(cli, "load_config", lambda: Cfg())
    monkeypatch.setattr(cli, "cmd_runs", lambda args, cfg: 0)
    monkeypatch.setattr(sys, "argv", ["media-agent", "runs"])
    assert cli.main() == 0
    err = capsys.readouterr().err
    assert "QBIT_PASS" in err and str(notify._LITERAL_MIN) in err
    assert "abc12" not in err


def test_redacting_context_wraps_stdout_and_stderr_and_restores(capsys):
    out0, err0 = sys.stdout, sys.stderr
    with runlog.redacting(_scrub):
        print(URL)
        print(f"err {KEY}", file=sys.stderr)
    assert (sys.stdout, sys.stderr) == (out0, err0)
    got = capsys.readouterr()
    assert KEY not in got.out and KEY not in got.err
    assert "api_key=***" in got.out


def test_stamped_run_output_is_scrubbed_too(capsys):
    with runlog.redacting(_scrub), runlog.stamped("RID"):
        print(URL)
    got = capsys.readouterr().out
    assert KEY not in got
    assert "[RID]" in got and "api_key=***" in got


def test_every_cli_command_output_goes_through_redaction(monkeypatch, capsys):
    """main() 对任何子命令都先装上打码层：`cli._log`（也就是 ctx.log 的出口）打出来的也遮掉。"""
    class Cfg:
        tmdb_api_key = KEY
        qbit_pass = ab_pass = llm_key = notify_smtp_pass = ""

    monkeypatch.setattr(cli, "load_config", lambda: Cfg())

    def fake_cmd(args, cfg):
        cli._log(f"[incomplete-season] TMDB 第 2 季集表读取失败：404 for url '{URL}'")
        print(f"stdout 里也有 {KEY[:16]}", end="", flush=True)
        print(KEY[16:])
        return 0

    monkeypatch.setattr(cli, "cmd_runs", fake_cmd)
    monkeypatch.setattr(sys, "argv", ["media-agent", "runs"])
    assert cli.main() == 0
    got = capsys.readouterr()
    assert KEY not in got.out and KEY not in got.err
    assert got.out == "stdout 里也有 ***\n"
    assert "api_key=***" in got.err


@pytest.mark.parametrize("command", ["scan", "diagnose", "apply"])
def test_uncaught_command_error_is_redacted_before_stderr_is_restored(lib, monkeypatch, capsys, command):
    lib.configure(tmdb_api_key=KEY, qbit_pass="")
    monkeypatch.setattr(cli, "load_config", lambda: lib.cfg)

    def crash(args, cfg):
        raise RuntimeError(f"request failed: {URL}") from ValueError(f"upstream {KEY}")

    monkeypatch.setattr(cli, f"cmd_{command}", crash)
    monkeypatch.setattr(sys, "argv", ["media-agent", command])
    before = sys.stdout, sys.stderr
    assert cli.main() == cli.EXIT_CRASH
    assert (sys.stdout, sys.stderr) == before
    got = capsys.readouterr()
    assert got.out == "" and KEY not in got.err
    assert "Traceback (most recent call last)" in got.err
    assert "ValueError: upstream ***" in got.err
    assert "RuntimeError: request failed:" in got.err and "api_key=***" in got.err


@pytest.mark.parametrize("interrupt", [KeyboardInterrupt, SystemExit])
def test_interrupts_still_propagate(lib, monkeypatch, interrupt):
    def stop(args, cfg):
        raise interrupt

    monkeypatch.setattr(cli, "load_config", lambda: lib.cfg)
    monkeypatch.setattr(cli, "cmd_scan", stop)
    monkeypatch.setattr(sys, "argv", ["media-agent", "scan"])
    with pytest.raises(interrupt):
        cli.main()
