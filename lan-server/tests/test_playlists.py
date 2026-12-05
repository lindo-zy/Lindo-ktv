import os
import shutil
import tempfile
import unittest

from lan_server.playlists import MAX_ITEMS, Playlists
from lan_server.queue import PlayQueue


class PlaylistsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "playlists.json")

    def tearDown(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_create_list_rename_delete(self) -> None:
        store = Playlists(self.path)
        created = store.create("开场必点")
        self.assertIsNotNone(created)
        self.assertEqual(created["name"], "开场必点")
        self.assertEqual(created["count"], 0)

        self.assertEqual(len(store.summary()), 1)
        detail = store.get(created["id"])
        self.assertEqual(detail["name"], "开场必点")

        renamed = store.rename(created["id"], "必点金曲")
        self.assertEqual(renamed["name"], "必点金曲")

        self.assertTrue(store.delete(created["id"]))
        self.assertFalse(store.delete(created["id"]))
        self.assertEqual(store.summary(), [])

    def test_blank_name_rejected(self) -> None:
        store = Playlists(self.path)
        self.assertIsNone(store.create("   "))
        created = store.create("正常")
        self.assertIsNone(store.rename(created["id"], ""))

    def test_add_and_remove_item(self) -> None:
        store = Playlists(self.path)
        created = store.create("测试")
        list_id = created["id"]

        self.assertIsNotNone(store.add_item(list_id, "8001.ts", "暗号", "周杰伦"))
        self.assertEqual(len(store.items(list_id)), 1)
        # 同一文件名不重复加入
        self.assertIsNone(store.add_item(list_id, "8001.ts"))
        self.assertEqual(len(store.items(list_id)), 1)

        self.assertTrue(store.remove_item(list_id, "8001.ts"))
        self.assertFalse(store.remove_item(list_id, "8001.ts"))
        self.assertEqual(store.items(list_id), [])

    def test_item_limit(self) -> None:
        store = Playlists(self.path)
        list_id = store.create("上限").get("id")
        for index in range(MAX_ITEMS):
            store.add_item(list_id, "%d.ts" % index)
        self.assertIsNone(store.add_item(list_id, "overflow.ts"))
        self.assertEqual(len(store.items(list_id)), MAX_ITEMS)

    def test_persistence(self) -> None:
        store = Playlists(self.path)
        list_id = store.create("持久化").get("id")
        store.add_item(list_id, "8002.ts", "海阔天空", "BEYOND")

        reopened = Playlists(self.path)
        detail = reopened.get(list_id)
        self.assertIsNotNone(detail)
        self.assertEqual(detail["name"], "持久化")
        self.assertEqual(detail["items"][0]["file"], "8002.ts")
        self.assertEqual(detail["items"][0]["title"], "海阔天空")

    def test_corrupt_file_treated_as_empty(self) -> None:
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        store = Playlists(self.path)
        self.assertEqual(store.summary(), [])


class QueueTopTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp()
        self.queue = PlayQueue(os.path.join(self.dir, "queue.json"))

    def tearDown(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_top_moves_item_to_head(self) -> None:
        first = self.queue.add("1.ts", title="一")
        self.queue.add("2.ts", title="二")
        third = self.queue.add("3.ts", title="三")

        self.assertTrue(self.queue.top(third["id"]))
        self.assertEqual([item["id"] for item in self.queue.list()],
                         [third["id"], first["id"], self.queue.list()[2]["id"]])

    def test_top_head_or_missing_returns_false(self) -> None:
        first = self.queue.add("1.ts")
        self.assertFalse(self.queue.top(first["id"]))       # 已在队头
        self.assertFalse(self.queue.top("nope"))            # 不存在

    def test_top_survives_restart(self) -> None:
        self.queue.add("1.ts")
        second = self.queue.add("2.ts")
        self.queue.top(second["id"])
        reopened = PlayQueue(os.path.join(self.dir, "queue.json"))
        self.assertEqual(reopened.next()["id"], second["id"])


if __name__ == "__main__":
    unittest.main()
