"""点歌队列的持久化与操作语义。"""
import os
import tempfile
import unittest

from lan_server.queue import PlayQueue


class PlayQueueTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "queue.json")
        self.queue = PlayQueue(self.path)

    def test_add_list_next(self):
        item = self.queue.add("1.ts", by="张三", title="歌", singer="人")
        self.assertEqual(self.queue.count(), 1)
        self.assertEqual(self.queue.next()["id"], item["id"])
        self.assertEqual(self.queue.list()[0]["by"], "张三")

    def test_empty(self):
        self.assertIsNone(self.queue.next())
        self.assertEqual(self.queue.list(), [])

    def test_persist(self):
        item = self.queue.add("1.ts")
        again = PlayQueue(self.path)
        self.assertEqual(again.count(), 1)
        self.assertEqual(again.next()["id"], item["id"])

    def test_done_and_remove(self):
        a = self.queue.add("1.ts")
        b = self.queue.add("2.ts")
        self.assertTrue(self.queue.done(a["id"]))
        self.assertEqual([x["id"] for x in self.queue.list()], [b["id"]])
        self.assertTrue(self.queue.remove(b["id"]))
        self.assertEqual(self.queue.count(), 0)
        self.assertFalse(self.queue.done("nope"))

    def test_clear(self):
        self.queue.add("1.ts")
        self.queue.clear()
        self.assertEqual(self.queue.count(), 0)


if __name__ == "__main__":
    unittest.main()
