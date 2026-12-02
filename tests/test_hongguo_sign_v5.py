# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

"""V5（v04.10.03 / 7.4.3.32）签名移植的上游向量测试。

三份向量都取自 beilunyang/openhongguo 的 testdata（由 SDK 在模拟器里直接
调用 libmetasec_ml.so 生成），落盘在 tests/fixtures/hongguo_sign/：
f13 字段 13、gorgon+helios 头、medusa 头。
"""

from __future__ import annotations

import base64
import binascii
import json
import struct
from pathlib import Path

from api.services import hongguo_sign as sign

_FIX = Path(__file__).resolve().parent / "fixtures" / "hongguo_sign"


def _vectors(name: str):
    for line in (_FIX / name).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            yield line


def test_f13_v5_matches_sdk():
    heads = tails = 0
    for line in _vectors("f13_v5.txt"):
        raw_hex, variant, want_hex = line.split(":")
        raw = binascii.unhexlify(raw_hex)
        want = binascii.unhexlify(want_hex)
        sm3, body = raw[:32], raw[32:48]
        ts = struct.unpack_from("<I", raw, 48)[0]
        assert sign._f13_v5_tail(want[:16]).hex() == want_hex[32:], line
        tails += 1
        # variant 列只是生成时的标签：上游测试也按标签直接调 head，不要求
        # f13_v5_variant 与标签一致（实现只覆盖 5/12 两个变体）。
        if variant == "5":
            assert sign._f13_v5_head_md5(sm3, body, ts).hex() == want_hex[:32], line
            heads += 1
        elif variant == "12":
            assert sign._f13_v5_head_sha(sm3, body, ts).hex() == want_hex[:32], line
            heads += 1
    assert heads >= 60 and tails >= 320


def test_gorgon_and_helios_v5_match_sdk():
    count = 0
    for line in _vectors("headers_v5.tsv"):
        raw_url, body_hex, ts_text, gorgon, helios = line.split("\t")
        body = None if body_hex == "-" else binascii.unhexlify(body_hex)
        ts = int(ts_text)
        query = raw_url.split("?", 1)[1]
        raw = binascii.unhexlify(gorgon)
        random = raw[2] | (raw[3] << 8)
        assert (
            sign.x_gorgon(query, body or b"", body is not None, ts, random, b"\x08\x00", 0x040A0300)
            == gorgon
        ), line
        seed = struct.unpack_from("<I", base64.b64decode(helios), 0)[0]
        assert sign.helios_v5(ts, seed) == helios, line
        count += 1
    assert count >= 8


def _emulator_env(env: dict) -> dict:
    return {
        "pid": env["PID"],
        "ppid": env["PPID"],
        "launch_ms": env["LaunchMillis"],
        "clock18": env["Clock18"],
        "clock19": env["Clock19"],
        "clock20": env["Clock20"],
        "channel": env["Channel"],
        "un_h": env["UnH"],
        "sts": env["Sts"],
        "fkd": env["Fkd"],
        "pd": env["Pd"],
        "lp": env["Lp"],
        "fl": env["Fl"],
        "status": sign._MEDUSA_V5_STATUS_EMULATOR,
        "device": None,
    }


def test_medusa_v5_matches_sdk():
    count = 0
    for line in _vectors("medusa_v5.tsv"):
        raw_url, body_hex, ts_text, device_id, env_json, rnd_json, want = line.split("\t")[:7]
        body = None if body_hex == "-" else binascii.unhexlify(body_hex)
        env = _emulator_env(json.loads(env_json))
        r = json.loads(rnd_json)
        rnd = {"message": r["Message"], "key": r["Key"], "packed": r["Packed"]}
        query = raw_url.split("?", 1)[1]
        assert sign.assemble_medusa_v5(query, body, int(ts_text), device_id, env, rnd) == want, (
            f"line {count}"
        )
        count += 1
    assert count >= 8


def test_medusa_v5_device_layout():
    query = (
        "device_platform=android&device_type=23127PN0CC&device_brand=Xiaomi&os_version=14"
        "&version_name=7.4.3.32&device_id=1234567890123456"
    )
    device = sign.medusa_device_of(query, "1234567890123456")
    assert device and device["model"] == "23127PN0CC"
    assert device["storage_free_gb"] < device["storage_gb"]

    env = dict(sign._medusa_process_env())
    env["device"] = device
    env["launch_ms"] = 1763459000000
    inp = None
    for offset in range(1024):
        inp = sign._new_medusa_v5_input(
            query + "&_rticket=" + str(1763460000000 + offset), None, 1763460000
        )
        if inp is not None:
            break
    assert inp is not None
    message = sign._medusa_v5_message(
        inp, "1234567890123456", env, {"message": 0, "key": 0, "packed": 0}
    )
    for field in (
        sign.proto_string(7, "7.4.3.32"),
        sign.proto_bytes(10, sign._MEDUSA_V5_FLAGS_DEVICE),
        sign.proto_sint(21, 369),
        sign.proto_string(30, "23127PN0CC"),
        sign.proto_string(31, "Xiaomi"),
        sign.proto_string(22, "14"),
        sign.proto_sint(1, 1000),
        sign.proto_string(6, "!noperm!"),
    ):
        assert field in message
