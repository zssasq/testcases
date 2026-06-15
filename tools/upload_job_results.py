import os
import json
import zipfile
import requests
from datetime import datetime

from dataclasses import dataclass, field
from pathlib import Path
import pandas as pd
from typing import Dict, List, Optional
import argparse
import traceback
import subprocess
import random


@dataclass
class Testcase:
    id: int
    uuid: str
    name: str
    local: Optional[str] = field(default=None)
    s3_key: Optional[str] = field(default=None)


def zip_dir(source_dir: str, output_filename: str, force_rewrite: bool = False):
    """压缩目录为 zip 文件"""
    if not force_rewrite and Path(output_filename).exists():
        return

    root_dir = Path(source_dir)
    with zipfile.ZipFile(output_filename, "w", zipfile.ZIP_DEFLATED) as zipf:
        for file in root_dir.rglob("*"):
            arcname = file.relative_to(root_dir)
            zipf.write(file, arcname)


def upload_to_s3(file_path: str, bucket: str, s3_key: str):
    """上传文件到 S3"""
    s3_path = f"s3://{bucket}/{s3_key}"
    cmd = f"aws --endpoint-url=http://auto-oss.iagproxy.senseauto.com --profile ad_fieldtest_upload s3 cp {file_path} {s3_path}"

    res = os.system(cmd)
    res_str = "successful" if res == 0 else "failed"
    print(f" Uploaded {res_str} {file_path} to s3://{bucket}/{s3_key}")

    return s3_path


def get_testcases_by_job_id(job_id: int, base_url: str) -> List[Testcase]:
    api_url = f"{base_url}/api/v1/sim/job/getJob"
    headers = {"Content-Type": "application/json", "system": "datapro"}
    data = {"id": job_id}
    resp = requests.post(api_url, headers=headers, json=data)
    # print(f"API Response: {resp.status_code}, {resp.text}")

    rep_json = resp.json()

    susbet_ids = []
    datasets = rep_json["data"]["datasets"]
    for dataset in datasets:
        for subset in dataset.get("subset", []):
            print(subset)
            susbet_ids.append(subset["id"])

    testcases = []
    for subset_id in susbet_ids:
        testcases.extend(get_testcases_by_dataset_id(subset_id, base_url))

    print(f"testcases: {len(testcases)}")

    return testcases


def get_testcases_by_dataset_id(dataset_id: int, base_url: str) -> List[Testcase]:
    api_url = f"{base_url}/api/data/dataset/sampleListSimplify"
    headers = {"Content-Type": "application/json", "system": "datapro"}
    req_data = {"page": 1, "pageSize": 1000, "subsetId": dataset_id, "versionNo": "11111111", "status": "exist"}

    res = []

    try:
        resp = requests.post(api_url, headers=headers, json=req_data)
        # print(f"API Response: {resp.status_code}, {resp.text}")

        rep_json = resp.json()
        testcase_cnt = rep_json["data"]["count"]
        testcase_list = rep_json["data"]["list"]

        print(f"subset {dataset_id} have {testcase_cnt} testcases")
        for testcase_obj in testcase_list:
            res.append(Testcase(testcase_obj["id"], testcase_obj["uuid"], testcase_obj["name"]))
    except Exception as e:
        traceback.print_exc()
    return res


def upload_testcase_result(job_id: int, testcase: Testcase, bucket: str, prefix: str):
    date = datetime.now()
    case_res_file = f"{testcase.name}_bag.zip"
    s3_key = f"{prefix}/{date.year}/{date.month}/{job_id}/{testcase.uuid}/rosbag_files/{case_res_file}"

    print(testcase)
    if testcase.local is None:
        return

    tmp_case_dir = Path("tmp", testcase.name)
    tmp_case_dir.mkdir(parents=True, exist_ok=True)

    tmp_case_res_file = tmp_case_dir / case_res_file
    zip_dir(testcase.local, tmp_case_res_file)
    s3_path = upload_to_s3(tmp_case_res_file, bucket, s3_key)

    print(s3_path)

    testcase.s3_key = s3_path


def find_local_result(testcase: Testcase, search_dir: str, strict: bool = True) -> str:
    if strict:
        search_root = Path(search_dir)
        hil_case_name = testcase.name[20:-7]
        result_dir = list(search_root.glob(f"**/*{hil_case_name}*"))
        if result_dir:
            return str(result_dir[0].resolve())

        return None
    else:
        search_root = Path(search_dir)
        data_pool = [str(x.resolve()) for x in search_root.iterdir() if x.is_dir()]
        return random.choice(data_pool)


def main(job_id: int, case_dir: str, env: str = "beta", strict: bool = True):
    if env == "beta":
        bucket = "sdc3-sim-2"
        prefix = "sim-test"
        base_url = "http://datapro-beta.senseauto.com"
    else:
        bucket = "sdc3-sim-2"
        prefix = "sim"
        base_url = "http://datapro.senseauto.com"

    testcases = get_testcases_by_job_id(job_id, base_url)

    uploaded_file = Path(case_dir, "upload_case_list.txt")
    with open(uploaded_file, "w") as fp:
        for idx, testcase in enumerate(testcases, start=1):
            print(f"Process: [{idx}/{len(testcases)}]  {testcase.name}")
            testcase.local = find_local_result(testcase, case_dir, strict=strict)
            upload_testcase_result(job_id, testcase, bucket, prefix)

            if testcase.s3_key is not None:
                fp.write(testcase.s3_key + "\n")
            else:
                print(f"Dont upload rsclbag for testcase: {testcase.name}")

    # summary
    hil_metric = str(Path(__file__).resolve().with_name("hil_metric"))
    cmds = [hil_metric, "-e", env, "-f", str(uploaded_file)]
    print(" ".join(cmds))

    process = subprocess.Popen(cmds, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for line in process.stdout:
        print(line, end="")  # 实时输出

    process.wait()


if __name__ == "__main__":

    parser = argparse.ArgumentParser("HIL testcase sync")

    parser.add_argument("-d", "--data_dir", type=str, help="Testcase result root path for upload")

    parser.add_argument(
        "-e", "--env", type=str, choices=["beta", "prod"], default="prod", help="Environment for upload"
    )

    parser.add_argument("-j", "--job_id", type=int, help="Job id")
    parser.add_argument(
        "--no-strict", dest="strict", action="store_false", help="Match laocl result files use no strict mode"
    )

    args = parser.parse_args()
    print(args)

    main(args.job_id, args.data_dir, env=args.env, strict=args.strict)
