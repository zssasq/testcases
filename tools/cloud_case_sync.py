"""
将本地case同步至 datapro

https://ones.ainewera.com/wiki/#/team/Ttz6FJha/space/8GkqRBmT/page/7ZYoG6aT


生成 zip: 2025_09_05_08_47_06_testybh1_simhil.zip
生成 data-tag.json

"""

import os
import json
import zipfile
import requests
from datetime import datetime

from dataclasses import dataclass
from pathlib import Path
import pandas as pd
from typing import Dict, List
import argparse


@dataclass
class TestCase:
    name: str
    path: str


def get_testcases(root_dir: str) -> List[TestCase]:
    search_dir = Path(root_dir)
    testcases = []
    for file in search_dir.glob("**/*.json"):
        case_dir = file.parent.resolve()
        case_name = case_dir.stem

        xosc_exist = len(list(case_dir.glob("*.xosc"))) > 0
        if not xosc_exist:
            print(f"Not found xosc file in case: {case_dir}, skiped")
            continue

        testcase = TestCase(case_name, str(case_dir))
        testcases.append(testcase)
    return sorted(testcases, key=lambda x: x.name)
    # return testcases


def zip_dir(source_dir: str, output_filename: str):
    """压缩目录为 zip 文件"""
    root_dir = Path(source_dir)
    with zipfile.ZipFile(output_filename, "w", zipfile.ZIP_DEFLATED) as zipf:
        for file in root_dir.rglob("*"):
            arcname = file.relative_to(root_dir)
            zipf.write(file, arcname)


def upload_to_s3(file_path: str, bucket: str, s3_key: str, endpoint_url=None, dry_run: bool = False):
    """上传文件到 S3"""
    cmd = f"aws --endpoint-url=http://auto-oss.iagproxy.senseauto.com --profile ad_fieldtest_upload s3 cp {file_path} s3://{bucket}/{s3_key}"

    if dry_run:
        print(cmd)
    else:
        res = os.system(cmd)
        res_str = "successful" if res == 0 else "failed"
        print(f" Uploaded {res_str} {file_path} to s3://{bucket}/{s3_key}")


def sync_testcase(case: TestCase, tmp_dir: str = "tmp", env: str = "beta", dry_run: bool = False):
    """
    local_case_dir: 本地case目录路径
    test_date: 测试日期，例如 2025_09_05
    test_duration: 测试时长（秒）
    env: 'beta' or 'prod'
    """

    # ========== 环境配置 ==========
    if env == "beta":
        bucket = "sdc3-beta"
        prefix = "beta/simHil"
        api_url = "http://datapro-beta.senseauto.com/api/data/meta/datatag"
    else:
        bucket = "sdc3-simcase-2"
        prefix = "simHil"
        api_url = "http://datapro.senseauto.com/api/data/meta/datatag"

    aws_endpoint = "http://auto-business.st-sh-01.sensecoreapi-oss.cn"

    ym, ymd = "2025_09", "2025_09_09"
    tmp_case_dir = Path(tmp_dir) / case.name
    tmp_case_dir.mkdir(parents=True, exist_ok=True)

    cloud_case_name = f"2025_09_09_08_00_00_{case.name}_simhil"

    # ========== 打包 zip ==========
    zip_file_name = f"{cloud_case_name}.zip"
    tmp_case_file = tmp_case_dir / zip_file_name
    zip_dir(case.path, tmp_case_file)

    # s3 路径 (示例：2025_09/2025_09_05/case_name/)
    s3_root = f"{prefix}/{ym}/{ymd}/{cloud_case_name}"

    s3_zip_key = f"{s3_root}/{cloud_case_name}.zip"
    s3_json_key = f"{s3_root}/data-tag.json"

    # ========== 上传 zip ==========
    upload_to_s3(tmp_case_file, bucket, s3_zip_key, endpoint_url=aws_endpoint, dry_run=dry_run)

    # ========== 生成 data-tag.json ==========
    data_tag = {
        "aws_endpoint": aws_endpoint,
        "data_link": f"s3://{bucket}/{s3_root}",
        "data_origin": "HIL仿真",
        "data_type": "simHil",
        "project": "仿真",
        "source": "HIL仿真",
        "test_date": ymd,
        "test_duration": 120,
        "generation_mode": "manual",
        "test_type": -1,
    }

    local_tag_file = tmp_case_dir / "data-tag.json"

    with open(local_tag_file, "w", encoding="utf-8") as f:
        json.dump(data_tag, f, ensure_ascii=False, indent=4)

    # 上传 json
    upload_to_s3(local_tag_file, bucket, s3_json_key, endpoint_url=aws_endpoint, dry_run=dry_run)

    # ========== 写入 ES ==========
    res = None
    if not dry_run:
        headers = {"Content-Type": "application/json", "system": "datapro"}
        resp = requests.post(api_url, headers=headers, json=data_tag)
        print(f"✅ ES Response: {resp.status_code}, {resp.text}")

        res = {"name": case.name, "uuid": resp.text}
    else:
        print(f"request api: {api_url}")

    return res


def process_all(case_dirs: List[str], env: str = "beta", dry_run: bool = False):
    tmp_dir = "tmp"
    testcases: List[TestCase] = []
    upload_res = []
    for case_dir in case_dirs:
        testcases.extend(get_testcases(case_dir))
    for idx, case in enumerate(testcases, start=1):
        print(f"Process: [{idx}/{len(testcases)}]  {case.name}")
        res = sync_testcase(case, tmp_dir=tmp_dir, env=env, dry_run=dry_run)
        if res is not None:
            upload_res.append(res)

    if upload_res:
        sumary_file = Path(tmp_dir) / "summary.json"
        with open(sumary_file, "w") as fp:
            json.dump(upload_res, fp=fp)

    print(f"Uplaod {len(testcases)} testcases to datapro")


if __name__ == "__main__":

    parser = argparse.ArgumentParser("HIL testcase sync")

    parser.add_argument("case_dir", nargs="+", type=str, help="Testcase dir for upload to datapro")

    parser.add_argument(
        "-e", "--env", type=str, choices=["beta", "prod"], default="prod", help="Environment for upload"
    )

    parser.add_argument("--dry_run", action="store_true", help="Only list testcases for update")

    args = parser.parse_args()

    process_all(args.case_dir, args.env, args.dry_run)
