import unittest
from types import SimpleNamespace

from episode_order import episode_info, build_episode_index, page_slice


def f(name, caption="", file_id=None, size=1):
    return SimpleNamespace(file_name=name, caption=caption, file_id=file_id or name, file_size=size)


class EpisodeInfoTests(unittest.TestCase):
    def test_english_season_and_episode(self):
        self.assertEqual(episode_info(f("Show S02E05.mkv")), (2, 5))

    def test_episode_only_has_no_season(self):
        self.assertEqual(episode_info(f("Show E07.mkv")), (None, 7))

    def test_bengali_season_and_episode(self):
        self.assertEqual(episode_info(f("শো সিরিজ ২ পর্ব ৫.mkv")), (2, 5))

    def test_bengali_episode_only(self):
        self.assertEqual(episode_info(f("শো পর্ব ১২.mkv")), (None, 12))

    def test_no_number_returns_none(self):
        self.assertEqual(episode_info(f("Trailer.mkv")), (None, None))


class EpisodeIndexTests(unittest.TestCase):
    def test_groups_by_season_and_skips_unnumbered(self):
        files = [f("A S01E01.mkv"), f("A S01E02.mkv"), f("A S02E01.mkv"), f("Trailer.mkv"), f("A E09.mkv")]
        index = build_episode_index(files)
        self.assertEqual(sorted(index[1].keys()), [1, 2])
        self.assertEqual(sorted(index[2].keys()), [1])
        self.assertEqual(sorted(index[None].keys()), [9])
        names = [x.file_name for bucket in index.values() for eps in bucket.values() for x in eps]
        self.assertNotIn("Trailer.mkv", names)

    def test_same_episode_multiple_files_kept(self):
        files = [f("A S01E01 720p.mkv", file_id="1", size=10), f("A S01E01 1080p.mkv", file_id="2", size=20)]
        index = build_episode_index(files)
        self.assertEqual(len(index[1][1]), 2)

    def test_duplicate_file_removed(self):
        files = [f("A S01E01.mkv", file_id="same"), f("A S01E01.mkv", file_id="same")]
        index = build_episode_index(files)
        self.assertEqual(len(index[1][1]), 1)

    def test_over_forty_episodes(self):
        files = [f(f"A S01E{n:02d}.mkv") for n in range(1, 66)]
        index = build_episode_index(files)
        self.assertEqual(len(index[1]), 65)


class PageSliceTests(unittest.TestCase):
    def test_first_page_of_forty(self):
        items, total, page = page_slice(list(range(1, 66)), 1, 40)
        self.assertEqual(len(items), 40)
        self.assertEqual((total, page), (2, 1))

    def test_last_page(self):
        items, total, page = page_slice(list(range(1, 66)), 2, 40)
        self.assertEqual(items, list(range(41, 66)))

    def test_page_out_of_range_is_clamped(self):
        _, total, page = page_slice(list(range(5)), 99, 40)
        self.assertEqual((total, page), (1, 1))

    def test_empty_list(self):
        self.assertEqual(page_slice([], 1, 40), ([], 1, 1))


if __name__ == "__main__":
    unittest.main()
