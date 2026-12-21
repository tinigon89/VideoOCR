from pathlib import Path

from videoocr import dropping
from videoocr.dropping import key_of, pick, plan_drop


def touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


class TestPlanDrop:
    def test_folder(self, tmp_path):
        folder = tmp_path / "Phim"
        folder.mkdir()
        plan = plan_drop([folder])
        assert plan.folder == folder and plan.files == [] and not plan.error

    def test_first_folder_wins_rest_ignored(self, tmp_path):
        a, b = tmp_path / "a", tmp_path / "b"
        a.mkdir(), b.mkdir()
        video = touch(tmp_path / "x.mp4")
        plan = plan_drop([a, video, b])
        assert plan.folder == a
        assert plan.ignored == [video, b]

    def test_videos_in_one_folder(self, tmp_path):
        v1, v2 = touch(tmp_path / "Tap1.mp4"), touch(tmp_path / "Tap2.MKV")
        plan = plan_drop([v2, v1])
        assert plan.folder == tmp_path
        assert plan.files == [v2, v1]
        assert not plan.recursive and not plan.documents

    def test_text_files_switch_to_documents(self, tmp_path):
        txt, docx = touch(tmp_path / "bai.txt"), touch(tmp_path / "ghi chu.docx")
        plan = plan_drop([txt, docx])
        assert plan.files == [txt, docx] and plan.documents

    def test_transcript_maps_to_its_video(self, tmp_path):
        video = touch(tmp_path / "Tap1.mp4")
        txt = touch(tmp_path / "Tap1.txt")
        plan = plan_drop([txt])
        assert plan.files == [video]
        # Kéo bản chép lời là muốn làm văn bản.
        assert plan.documents

    def test_subtitle_maps_to_video_or_is_ignored(self, tmp_path):
        video = touch(tmp_path / "Tap1.mp4")
        srt = touch(tmp_path / "Tap1.srt")
        lone = touch(tmp_path / "Khac.stt")
        plan = plan_drop([srt, lone])
        assert plan.files == [video]
        assert plan.ignored == [lone]
        assert not plan.documents

    def test_same_video_twice_counted_once(self, tmp_path):
        video = touch(tmp_path / "Tap1.mp4")
        srt = touch(tmp_path / "Tap1.srt")
        assert plan_drop([video, srt]).files == [video]

    def test_unsupported_only(self, tmp_path):
        junk = touch(tmp_path / "anh.png")
        plan = plan_drop([junk])
        assert plan.error and plan.ignored == [junk] and plan.folder is None

    def test_subfolders_use_common_parent(self, tmp_path):
        v1 = touch(tmp_path / "Phim" / "Mua1" / "a.mp4")
        v2 = touch(tmp_path / "Phim" / "Mua2" / "b.mp4")
        plan = plan_drop([v1, v2])
        assert plan.folder == tmp_path / "Phim"
        assert plan.recursive

    def test_scattered_across_drive_root_refused(self, tmp_path, monkeypatch):
        v1 = touch(tmp_path / "a" / "x.mp4")
        v2 = touch(tmp_path / "b" / "y.mp4")
        # Giả như thư mục cha chung là gốc ổ đĩa.
        monkeypatch.setattr(dropping.os.path, "commonpath", lambda _p: "C:\\")
        plan = plan_drop([v1, v2])
        assert plan.error and plan.folder is None

    def test_other_drive_refused(self, tmp_path, monkeypatch):
        v1 = touch(tmp_path / "a" / "x.mp4")
        v2 = touch(tmp_path / "b" / "y.mp4")

        def boom(_paths):
            raise ValueError("Paths don't have the same drive")

        monkeypatch.setattr(dropping.os.path, "commonpath", boom)
        assert plan_drop([v1, v2]).error

    def test_missing_path_ignored(self, tmp_path):
        assert plan_drop([tmp_path / "khong-co.mp4"]).error


class TestPick:
    ORDER = ["a", "b", "c", "d"]

    def test_only_moves_to_front_in_table_order(self):
        order, unpicked = pick(self.ORDER, {"b"}, ["d", "b"], only=True)
        assert order == ["b", "d", "a", "c"]
        assert unpicked == {"a", "c"}

    def test_add_keeps_order_and_other_ticks(self):
        order, unpicked = pick(self.ORDER, {"b", "c", "d"}, ["c"], only=False)
        assert order == self.ORDER
        assert unpicked == {"b", "d"}

    def test_nothing_found(self):
        order, unpicked = pick(self.ORDER, set(), [], only=True)
        assert order == self.ORDER and unpicked == set(self.ORDER)


def test_key_ignores_case_and_slashes(tmp_path):
    assert key_of(str(tmp_path).upper() + "/A.MP4") == key_of(tmp_path / "a.mp4")


def test_describe():
    paths = [Path(f"{i}.mp4") for i in range(5)]
    assert dropping.describe(paths) == "0.mp4, 1.mp4, 2.mp4 và 2 file khác"
    assert dropping.describe(paths[:2]) == "0.mp4, 1.mp4"
