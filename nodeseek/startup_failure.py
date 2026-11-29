"""Notify when a prerequisite prevented the NodeSeek script from starting."""

import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import notify


def main():
    # Keep verification and LinuxSB-only runs silent, even when a caller errs.
    if any(os.environ.get(key, "").lower() in ("true", "1")
           for key in ("NS_VERIFY_ONLY", "LINUXSB_ONLY")):
        return 0
    if os.environ.get("NS_RUN_OUTCOME") != "skipped":
        return 0

    if os.environ.get("NS_REGRESSION_OUTCOME") == "failure":
        reason = "签到前的离线回归检查失败，NodeSeek / DeepFlood 签到未执行。"
    elif os.environ.get("NS_WARP_OUTCOME") == "failure":
        reason = "WARP 代理启动或连接验证失败，NodeSeek / DeepFlood 签到未执行。"
    else:
        reason = "前置步骤未完成，NodeSeek / DeepFlood 签到未执行。"
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    run_id = os.environ.get("GITHUB_RUN_ID", "")
    if repo and run_id:
        reason += f"\n运行详情：{server}/{repo}/actions/runs/{run_id}"
    results = notify.send("NodeSeek 每日任务未执行", reason, scope="NODESEEK")
    return int(any(result not in ("sent", "skipped") for result in results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
