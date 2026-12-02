# -*- coding: utf-8 -*-
# Copyright (c) 2026 龚进
#
# This file is part of MediaCrawler Workbench project.
# Licensed under the Non-Commercial Learning License. See LICENSE in the project root.

# -*- coding: utf-8 -*-
# @Name: Programmer Ajiang-Relakkes
# @Time    : 2024/6/2 19:54
# @Desc    :

import socket
import time
import unittest

from cache.redis_cache import RedisCache


def _redis_available() -> bool:
    """这些用例依赖本机真实 Redis；6379 没起就整类跳过，不当作回归。"""
    try:
        with socket.create_connection(("127.0.0.1", 6379), timeout=0.5):
            return True
    except OSError:
        return False


@unittest.skipUnless(_redis_available(), "本机 127.0.0.1:6379 未运行 Redis，环境依赖用例跳过")
class TestRedisCache(unittest.TestCase):

    def setUp(self):
        self.redis_cache = RedisCache()

    def test_set_and_get(self):
        self.redis_cache.set('key', 'value', 10)
        self.assertEqual(self.redis_cache.get('key'), 'value')

    def test_expired_key(self):
        self.redis_cache.set('key', 'value', 1)
        time.sleep(2)  # wait for the key to expire
        self.assertIsNone(self.redis_cache.get('key'))

    def test_keys(self):
        self.redis_cache.set('key1', 'value1', 10)
        self.redis_cache.set('key2', 'value2', 10)
        keys = self.redis_cache.keys('*')
        self.assertIn('key1', keys)
        self.assertIn('key2', keys)

    def tearDown(self):
        # self.redis_cache._redis_client.flushdb()  # Clear redis database
        pass


if __name__ == '__main__':
    unittest.main()
