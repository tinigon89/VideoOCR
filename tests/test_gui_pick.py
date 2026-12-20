"""Chọn video cần làm trên bảng, và làm đúng thứ tự đang hiện."""

import pytest

tk = pytest.importorskip("tkinter")


@pytest.fixture
def app(tmp_path, monkeypatch):
    # Không đụng vào cấu hình thật của người dùng.
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    try:
        window = tk.Tk()
    except tk.TclError:
        pytest.skip("không có màn hình để dựng cửa sổ")
    from videoocr.gui import App
    from videoocr.scanner import scan_entries

    folder = tmp_path / "phim"
    folder.mkdir()
    for name in ("a1.mp4", "a2.mp4", "a3.mp4"):
        (folder / name).write_bytes(b"x")
    application = App(window)
    application.var_dir.set(str(folder))
    application._apply_scan(application.scan_generation, scan_entries(folder))
    yield application
    try:
        window.destroy()
    except tk.TclError:
        pass


def names(paths):
    return [p.name for p in paths]


def test_everything_is_picked_at_first(app):
    assert names(app.merge_order()) == ["a1.mp4", "a2.mp4", "a3.mp4"]


def test_unpicked_video_is_left_out(app):
    key = app.order[1]
    app._toggle_pick(key)
    image = app.tree.item(key, "image")[0]
    assert image == str(app.dots[(False, app._row_status(key))])
    assert names(app.merge_order()) == ["a1.mp4", "a3.mp4"]
    app._toggle_pick(key)
    assert names(app.merge_order()) == ["a1.mp4", "a2.mp4", "a3.mp4"]


def test_runs_follow_table_order(app):
    last = app.order[2]
    app.tree.move(last, "", 0)
    app._sync_order()
    assert names(app.merge_order()) == ["a3.mp4", "a1.mp4", "a2.mp4"]


def test_heading_toggles_all(app):
    app._toggle_all()
    assert app.merge_order() == []
    assert str(app.tree.heading("#0", "image")) == str(app.heading_marks[False])
    app._toggle_all()
    assert str(app.tree.heading("#0", "image")) == str(app.heading_marks[True])
    assert len(app.merge_order()) == 3


def test_launch_passes_picked_videos_in_order(app, monkeypatch):
    seen = {}

    def action(settings, emit, cancel, videos=None):
        seen["videos"] = videos

    app._toggle_pick(app.order[0])
    app.tree.move(app.order[2], "", 0)
    app._sync_order()
    app._launch(action, "chạy thử", "docx")
    app.worker.join(timeout=5)
    assert names(seen["videos"]) == ["a3.mp4", "a2.mp4"]


def test_text_files_show_in_docx_mode_unpicked(app, monkeypatch):
    folder = __import__("pathlib").Path(app.var_dir.get())
    (folder / "ghi chep.txt").write_text("câu một.\n", encoding="utf-8")
    from videoocr.scanner import scan_entries
    app._apply_scan(app.scan_generation, scan_entries(folder, documents=True))

    app._navigate("docx")
    key = str(folder / "ghi chep.txt")
    assert app.tree.exists(key)
    assert key in app.unpicked                       # chưa tích, khỏi gửi nhầm
    assert "ghi chep.txt" not in names(app.merge_order())

    app._navigate("srt")
    assert not app.tree.exists(key)                  # chế độ phụ đề không có file văn bản
    assert names(app.merge_order()) == ["a1.mp4", "a2.mp4", "a3.mp4"]


def test_open_output_needs_a_finished_file(app, monkeypatch):
    opened, notes = [], []
    monkeypatch.setattr("videoocr.gui._open_path", lambda path, select=False:
                        opened.append((path.name, select)))
    monkeypatch.setattr("videoocr.gui.messagebox.showinfo", lambda *a: notes.append(a[0]))
    key = app.order[0]
    app.tree.selection_set(key)
    app._open_output()
    assert notes == ["Chưa có file"] and not opened
    app.by_path[key].srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nx\n", encoding="utf-8")
    app._open_output()
    app._open_folder()
    assert opened == [("a1.srt", False), ("a1.srt", True)]
