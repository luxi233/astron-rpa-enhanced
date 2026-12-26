"""Redis 指令集单元测试（覆盖全部 19 条原子指令）。"""

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

try:
    import astronverse.actionlib  # noqa: F401
except Exception:
    _av = sys.modules.setdefault("astronverse", types.ModuleType("astronverse"))
    _al = types.ModuleType("astronverse.actionlib")

    class _EnumItem:
        def __init__(self, v):
            self.value = v

    class _AtomicFormType:
        DEFAULTPASSWORD = _EnumItem("DEFAULTPASSWORD")
        INPUT_PYTHON_TEXTAREAMODAL_VARIABLE = _EnumItem("INPUT_PYTHON_TEXTAREAMODAL_VARIABLE")

    class _AtomicFormTypeMeta:
        def __init__(self, *args, **kwargs):
            pass

    _al.AtomicFormType = _AtomicFormType
    _al.AtomicFormTypeMeta = _AtomicFormTypeMeta
    _atomic_mod = types.ModuleType("astronverse.actionlib.atomic")

    class _AtomicMg:
        @staticmethod
        def param(*args, **kwargs):
            return {}

        @staticmethod
        def atomic(*args, **kwargs):
            def _dec(fn):
                return fn

            return _dec

    _atomic_mod.atomicMg = _AtomicMg
    sys.modules["astronverse.actionlib"] = _al
    sys.modules["astronverse.actionlib.atomic"] = _atomic_mod

from astronverse.database.redis_ext import Redis, RedisConnectionHandle


class _FakeRedisClient:
    def __init__(self):
        self.strings = {}
        self.lists = {}
        self.hashes = {}
        self.sets = {}
        self.ttls = {}
        self.closed = False

    def ping(self):
        return True

    def close(self):
        self.closed = True

    def set(self, key, value, ex=None, nx=False, xx=False):
        if nx and key in self.strings:
            return False
        if xx and key not in self.strings:
            return False
        self.strings[key] = value
        if ex is not None:
            self.ttls[key] = ex
        return True

    def get(self, key):
        return self.strings.get(key)

    def rpush(self, key, *values):
        lst = self.lists.setdefault(key, [])
        lst.extend(values)
        return len(lst)

    def lpush(self, key, *values):
        lst = self.lists.setdefault(key, [])
        for v in values:
            lst.insert(0, v)
        return len(lst)

    def rpop(self, key):
        lst = self.lists.get(key, [])
        return lst.pop() if lst else None

    def lpop(self, key):
        lst = self.lists.get(key, [])
        return lst.pop(0) if lst else None

    def lrange(self, key, start, end):
        lst = self.lists.get(key, [])
        n = len(lst)
        if start < 0:
            start = max(0, n + start)
        if end < 0:
            end = n + end
        return lst[start : end + 1] if end >= start else []

    def llen(self, key):
        return len(self.lists.get(key, []))

    def lindex(self, key, index):
        lst = self.lists.get(key, [])
        try:
            return lst[index]
        except IndexError:
            return None

    def hkeys(self, key):
        return list(self.hashes.get(key, {}).keys())

    def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    def hget(self, key, field):
        return self.hashes.get(key, {}).get(field)

    def hset(self, key, name=None, value=None, mapping=None):
        h = self.hashes.setdefault(key, {})
        added = 0
        if mapping:
            for k, v in mapping.items():
                if k not in h:
                    added += 1
                h[k] = v
        elif name is not None:
            if name not in h:
                added += 1
            h[name] = value
        return added

    def expire(self, key, seconds):
        exists = any(key in store for store in (self.strings, self.lists, self.hashes, self.sets))
        if exists:
            self.ttls[key] = seconds
            return True
        return False

    def smembers(self, key):
        return set(self.sets.get(key, set()))

    def sadd(self, key, *values):
        s = self.sets.setdefault(key, set())
        before = len(s)
        s.update(values)
        return len(s) - before

    def srem(self, key, *values):
        s = self.sets.get(key, set())
        removed = 0
        for v in values:
            if v in s:
                s.remove(v)
                removed += 1
        return removed


class TestRedisExt(unittest.TestCase):
    def test_all_19_commands(self):
        fake = _FakeRedisClient()
        fake_mod = types.SimpleNamespace(Redis=mock.MagicMock(return_value=fake))
        with mock.patch("astronverse.database.redis_ext._load_redis_module", return_value=fake_mod):
            conn = Redis.connect(host="127.0.0.1", port=6379, db=0, password="pwd")
        self.assertIsInstance(conn, RedisConnectionHandle)

        # String
        self.assertTrue(Redis.set_string(conn, "k1", "v1", ex=60))
        self.assertEqual(Redis.get_string(conn, "k1"), "v1")
        self.assertEqual(fake.ttls["k1"], 60)

        # List
        self.assertEqual(Redis.list_rpush(conn, "lst", ["b", "c"]), 2)
        self.assertEqual(Redis.list_lpush(conn, "lst", "a"), 3)
        self.assertEqual(Redis.list_len(conn, "lst"), 3)
        self.assertEqual(Redis.list_range(conn, "lst", 0, -1), ["a", "b", "c"])
        self.assertEqual(Redis.list_index(conn, "lst", 1), "b")
        self.assertEqual(Redis.list_index(conn, "lst"), ["a", "b", "c"])
        self.assertEqual(Redis.list_lpop(conn, "lst"), "a")
        self.assertEqual(Redis.list_rpop(conn, "lst"), "c")
        self.assertEqual(Redis.list_len(conn, "lst"), 1)

        # Hash
        self.assertEqual(Redis.hash_set(conn, "h1", field="name", value="Alice"), 1)
        self.assertEqual(Redis.hash_set(conn, "h1", mapping={"role": "admin", "level": "5"}), 2)
        self.assertEqual(Redis.hash_get(conn, "h1", "name"), "Alice")
        self.assertEqual(set(Redis.hash_keys(conn, "h1")), {"name", "role", "level"})
        self.assertEqual(Redis.hash_get_all(conn, "h1"), {"name": "Alice", "role": "admin", "level": "5"})

        # Expire
        self.assertTrue(Redis.expire(conn, "h1", 120))
        self.assertEqual(fake.ttls["h1"], 120)

        # Set
        self.assertEqual(Redis.set_add(conn, "s1", ["x", "y", "z"]), 3)
        self.assertEqual(set(Redis.set_members(conn, "s1")), {"x", "y", "z"})
        self.assertEqual(Redis.set_remove(conn, "s1", "y"), 1)
        self.assertEqual(set(Redis.set_members(conn, "s1")), {"x", "z"})

        # Close
        self.assertTrue(Redis.close(conn)["closed"])
        self.assertTrue(fake.closed)
        with self.assertRaises(RuntimeError):
            Redis.get_string(conn, "k1")


if __name__ == "__main__":
    unittest.main()
