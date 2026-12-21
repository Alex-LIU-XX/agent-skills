#!/usr/bin/env python3
"""Render a DLC CreateJob request and optionally submit it.

Default mode is a read-only dry-run that redacts secrets.  Actual submission
requires a matching approval record written by approve_plan.py after explicit
user confirmation.

The Alibaba Cloud SDK is imported only for submission.  If it is missing and
``uv`` is available, the script re-executes itself through
``uv run --with alibabacloud_pai_dlc20201203``.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import urllib.request
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from planlib import (  # noqa: E402
    atomic_write,
    build_job_request,
    summarize_plan,
    validate_plan,
    verify_approval,
)
from yaml_subset import YamlSubsetError  # noqa: E402

_SDK_IMPORT = "alibabacloud_pai_dlc20201203"


def _ensure_sdk() -> None:
    try:
        import alibabacloud_pai_dlc20201203  # noqa: F401
        return
    except ImportError:
        pass
    if os.environ.get("DLC_SKILL_UV_REEXEC") == "1":
        print(
            "ERROR: uv 重新执行后仍无法导入 alibabacloud_pai_dlc20201203",
            file=sys.stderr,
        )
        raise SystemExit(1)
    uv = shutil.which("uv")
    if not uv:
        print(
            "ERROR: 提交需要 Python SDK alibabacloud_pai_dlc20201203，"
            "当前环境未安装且找不到 uv。请安装 SDK 后重试。",
            file=sys.stderr,
        )
        raise SystemExit(1)
    print(
        ">> 当前 Python 没有 alibabacloud_pai_dlc20201203，使用 uv 临时拉取并重跑...",
        file=sys.stderr,
    )
    env = dict(os.environ)
    env["DLC_SKILL_UV_REEXEC"] = "1"
    os.execvpe(
        uv,
        [
            uv,
            "run",
            "--no-project",
            "--quiet",
            "--with",
            "alibabacloud_pai_dlc20201203",
            "python",
            str(Path(__file__).resolve()),
            *sys.argv[1:],
        ],
        env,
    )


def _required_secret_values(data: Mapping[str, Any]) -> Tuple[Dict[str, str], list[str]]:
    values: Dict[str, str] = {}
    missing: list[str] = []
    for name in (data.get("dlc") or {}).get("secret_envs") or []:
        value = os.environ.get(name)
        if value:
            values[name] = value
        else:
            missing.append(name)
    return values, missing


def _credentials(credentials_uri: Optional[str]) -> Tuple[Dict[str, Optional[str]], str]:
    ak = os.environ.get("ALIBABA_CLOUD_ACCESS_KEY_ID") or os.environ.get(
        "ALIYUN_ACCESS_KEY_ID"
    )
    sk = os.environ.get("ALIBABA_CLOUD_ACCESS_KEY_SECRET") or os.environ.get(
        "ALIYUN_ACCESS_KEY_SECRET"
    )
    if ak and sk:
        return (
            {
                "ak": ak,
                "sk": sk,
                "token": os.environ.get("ALIBABA_CLOUD_SECURITY_TOKEN"),
            },
            "静态 AK（环境变量）",
        )

    uri = credentials_uri or os.environ.get(
        "DLC_CREDENTIALS_URI", "http://localhost:7002/api/v1/credentials/0"
    )
    try:
        with urllib.request.urlopen(uri, timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(
            "找不到阿里云 DLC 凭证：既没有 ALIBABA_CLOUD_ACCESS_KEY_ID/SECRET，"
            f"也无法从 DSW 凭证服务读取 ({uri}): {exc}"
        ) from exc

    try:
        return (
            {
                "ak": payload["AccessKeyId"],
                "sk": payload["AccessKeySecret"],
                "token": payload.get("SecurityToken"),
            },
            f"DSW 凭证服务 ({uri})",
        )
    except KeyError as exc:
        raise RuntimeError(f"DSW 凭证服务返回格式异常，缺少字段: {exc}") from exc


def _create_job(body: Mapping[str, Any], region: str, endpoint: str = "", credentials_uri: Optional[str] = None) -> Tuple[str, str]:
    _ensure_sdk()
    cred, how = _credentials(credentials_uri)
    try:
        from alibabacloud_pai_dlc20201203 import models as dlc_models
        from alibabacloud_pai_dlc20201203.client import Client
        from alibabacloud_tea_openapi import models as open_api_models
    except ImportError as exc:
        print(f"ERROR: 导入 DLC SDK 失败: {exc}", file=sys.stderr)
        raise SystemExit(1)

    config = open_api_models.Config(
        access_key_id=cred["ak"],
        access_key_secret=cred["sk"],
        security_token=cred["token"],
        endpoint=endpoint or f"pai-dlc.{region}.aliyuncs.com",
        region_id=region,
    )
    client = Client(config)
    request = dlc_models.CreateJobRequest()
    request.from_map(dict(body))
    response = client.create_job(request)
    job_id = ""
    if getattr(response, "body", None) is not None:
        job_id = getattr(response.body, "job_id", "") or ""
    if not job_id:
        raise RuntimeError(f"DLC CreateJob 未返回 job_id: {response!r}")
    return job_id, how


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="校验确认记录 → 渲染/提交阿里云 PAI-DLC PyTorchJob"
    )
    parser.add_argument("plan", help="已确认的 DLC 训练计划 YAML")
    parser.add_argument("--repo", default=None, help="仓库根（默认 git root）")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只渲染脱敏后的 DLC CreateJob 请求，不提交（默认行为）",
    )
    parser.add_argument(
        "--submit",
        action="store_true",
        help="真正提交到 DLC；必须已有 approve_plan.py 写的确认记录",
    )
    parser.add_argument(
        "--json-out",
        default="",
        help="把脱敏后的 CreateJob JSON 写到此文件（可选）",
    )
    parser.add_argument(
        "--credentials-uri",
        default=None,
        help="DSW 凭证服务地址（默认 localhost:7002/api/v1/credentials/0）",
    )
    args = parser.parse_args(argv)

    if args.submit and args.dry_run:
        print("ERROR: --submit 与 --dry-run 不能同时使用", file=sys.stderr)
        return 2
    plan = Path(args.plan).expanduser().resolve()
    if not plan.is_file():
        print(f"ERROR: plan 不存在: {plan}", file=sys.stderr)
        return 1

    try:
        result = validate_plan(plan, repo_root=args.repo)
    except YamlSubsetError as exc:
        print(f"ERROR: YAML 解析失败: {exc}", file=sys.stderr)
        return 1
    if not result.ok:
        for item in result.errors:
            print(f"ERROR: {item}", file=sys.stderr)
        return 1

    secret_values, missing_secrets = _required_secret_values(result.data)
    if missing_secrets:
        message = "宿主环境缺少 dlc.secret_envs 指定的变量: " + ", ".join(missing_secrets)
        if args.submit:
            print(f"ERROR: {message}", file=sys.stderr)
            return 1
        print(f"WARN: {message}（dry-run 中已脱敏占位）")

    approval = None
    approval_errors = []
    if args.submit:
        approval, approval_errors = verify_approval(plan)
        if approval_errors:
            for item in approval_errors:
                print(f"ERROR: {item}", file=sys.stderr)
            return 2
        print(
            f"APPROVAL: by={approval.get('approved_by')} at={approval.get('approved_at')} "
            f"sha256={approval.get('plan_sha256')}"
        )
    else:
        approval, approval_errors = verify_approval(plan)
        if approval_errors:
            print(
                "NOTE: dry-run 不要求确认记录；真正提交前仍必须先展示 YAML、"
                "让使用者确认并运行 approve_plan.py。"
            )
        else:
            print(
                f"APPROVAL: by={approval.get('approved_by')} at={approval.get('approved_at')}"
            )

    # Pull the SDK only after cheap gates (approval/secret) pass, so a failed
    # confirmation never triggers an SDK download.  A re-exec prints output once.
    if args.submit:
        _ensure_sdk()

    print(summarize_plan(result.data))
    print("")
    print(f"PLAN_SHA256={result.plan_sha256}")

    redacted = build_job_request(result.data, secret_values=None)
    redacted_text = json.dumps(redacted, ensure_ascii=False, indent=2) + "\n"
    if args.json_out:
        json_out = Path(args.json_out).expanduser()
        if not json_out.is_absolute():
            json_out = result.repo_root / json_out
        atomic_write(json_out, redacted_text)

    if args.submit:
        body = build_job_request(result.data, secret_values=secret_values)
        dlc = result.data.get("dlc") or {}
        print(">> 正在提交阿里云 PAI-DLC ...")
        try:
            job_id, credential_source = _create_job(
                body,
                region=str(dlc.get("region", "")),
                endpoint=str(dlc.get("endpoint", "")),
                credentials_uri=args.credentials_uri,
            )
        except SystemExit:
            raise
        except Exception as exc:
            print(f"ERROR: DLC 提交失败: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 3
        print(f"JOB_ID={job_id}")
        print(f"CREDENTIALS={credential_source}")
        print(
            "CONSOLE=https://pai.console.aliyun.com/"
            f"?regionId={dlc.get('region', '')}#/dlc-jobs"
        )
        return 0

    print("")
    print("=== DLC CreateJob request (dry-run, secrets redacted) ===")
    sys.stdout.write(redacted_text)
    print("")
    print("DRY-RUN ONLY: 未提交。确认以上内容后，使用者确认 -> approve_plan.py -> --submit。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
