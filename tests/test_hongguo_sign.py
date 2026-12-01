# -*- coding: utf-8 -*-
# 向量来自参考实现 beilunyang/openhongguo 的 sign_test.go：
# 同输入必须得到同签名，否则移植有错。

from __future__ import annotations

from server.api.services.hongguo_sign import (
    assemble_helios,
    assemble_medusa,
    sm3_sum,
    x_gorgon,
    _key_hash,
    _xmxor,
)

QUERY = (
    "iid=7100000000000012&device_id=7100000000000011&ac=wifi&channel=update_64"
    "&aid=8662&app_name=novelread&version_code=71332&version_name=7.1.3.32"
    "&device_platform=android&os=android&ssmix=a&device_type=25053RT47C"
    "&device_brand=Redmi&language=zh&os_api=36&os_version=16"
    "&manifest_version_code=71332&resolution=1280*2772&dpi=520"
    "&update_version_code=71332&host_abi=arm64-v8a&dragon_device_type=phone"
    "&pv_player=71332&compliance_status=0&need_personal_recommend=1"
    "&player_so_load=1&is_android_pad_screen=0"
    "&ts=1700000000&_rticket=1700000000123"
)

BODY = b'{"a":1}'
KHRONOS = 1_700_000_000


def test_sm3_known_vector():
    assert sm3_sum(b"abc").hex() == (
        "66c7f0f462eeedd9d1f2d46bdc10e4e24167c4875cf2f7a2297da02b8f4ba8e0"
    )


def test_gorgon_matches_reference():
    assert x_gorgon(QUERY, BODY, True, KHRONOS, 0x1234) == (
        "84043412400154ed198c3230d5ff1364e71df6105a46126993c0"
    )


def test_helios_matches_reference():
    assert (
        assemble_helios(KHRONOS, 2_028_160_147)
        == "k0TjeBWFFnRXfkeKlh3Hmx1jLjrfhgCasqsF4XvB1+0eB1Mw"
    )


def test_key_hash_and_xmxor_match_reference():
    digest, seed = _key_hash(
        bytes.fromhex("8ebdfa3806ecc5cee79423e6029ed82540bc2218bb7eaef71cb691f7aa8aa2f5"),
        2_378_451_149,
    )
    assert digest.hex() == "1b35023431b99a949ab7b70fc50a30216076492a6229d102a7a33fa3a1104170"
    assert seed.hex() == "b0dff9ff"
    mixed = _xmxor(b"0123456789abcdefghij", digest)
    assert mixed.hex() == "5c69c37694106e8cbdb2e074619a1dda6c5a5a65"


def test_medusa_matches_reference():
    medusa = assemble_medusa(
        "https://api5-normal-sinfonlineb.fqnovel.com/x/v1?aid=8662&device_id=7100000000000011&ts=1700000000",
        BODY,
        True,
        KHRONOS,
        "7100000000000011",
        "7.1.3.32",
        {
            "env_launch": 103,
            "env_pid": 11691,
            "now_secs": KHRONOS,
            "message_random": 1_273_073_252,
            "random": 2_378_451_149,
            "packed_random": 2_253_366_658,
            "gorgon_random": 0,
            "helios_random": 0,
        },
    )
    assert medusa == (
        "A/FTZfcZDJ/XJo9e1tubFVc+Mn3NSAABthXCoU+OAdYPONbwm9+RyUZ1cbOs05Yl1aeIPCOGtW+GK2b4gMoFqK69oa1CtJNpHvFQ90KOznW75N3Iac3SIC2SIL/AEUa1LqRKHJc0OVAOzCUSF1PpwjNvKQMxteguS4MtQqRWQiRv25xZVCxPuR4K155Yu2XGsfoblNT6sUx3M9mDqh8WhMpoRbPjSwAij42sVoYMhYUMcyYL73j0agwgsSu/bMNgpLXppp9Hd7KwpiRPFCyDMGP892DPSagFV+ndwVa0M9GGxB3ksAgAUUr91XV5uEUA6/MJpv7AUUEpFfk101bKFHLmflVjL4B9K4OEos6OgkIx2gloIAOULcEBroYDODhlyRqqKT7TX53G09xaFF/YpqtuOC6ZkfG6MOBtYCrCeqgLtoubTaE/xh0VOVRVS/mQWvXYhS00Tqcb/ywQaQzDm1eBAxc1SgDLnzwzLAPLrmDI4rDLqaAWcL6yhsqXydzBShsdZOwreQE9pHzhm3Kaw1ZdV/FLHMqIKnuGoGOOAv19acvxPext43+ckznl5fV5pIj1txHIxcgg8/fQMx0xYM9ubLBnL3lZr+x7226u1kUngjM/IFDSCsVcs3QRzyjAGo+2SWLa8Sicyiq1QsQB5Xw0KWMNlA7lA8dRmxrs2ANytt9GeELT6TZqAWwwoCRbae6aXm+j2qgybmCrmffHBE3gZWgQ8pTjpWWRedesWrwwfioLmyWqRmZRl9TgaWiJpFQZwLFz9WnDhbk8/rFeQjtPH+/my02pcdEXl2Onwwg7/iS5nhWwmKn/k378VIdufE0rFeIAKs9npH8SwAuxaT0GEiWv0AZuXppB6clslZlunKcJHHZK2g/UtbSWEodVLcYPhnFt7cZe46GeFxdSUxNb26BpkjTtwLQGqVFFlFqGb5ijjxz6BVEBpXbZVpLW0+OKFDlfKj166UTiQdk4GfWp28mwvGYFiVqlBOew//nfsP/4n8SN"
    )
