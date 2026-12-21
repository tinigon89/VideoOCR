"""Kéo thả thư mục, file vào cửa sổ: hỏi gì, tích gì, và không nhận khi đang chạy."""

import threading
import time
from pathlib import Path

import pytest

tk = pytest.importorskip("tkinter")


@pytest.fixture
def app(tmp_path, monkeypatch):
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

    def scan_now():
        # Quét ngay tại chỗ thay vì ở thread riêng.
        application._apply_scan(application.scan_generation, scan_entries(
            Path(application.var_dir.get()), recursive=application.var_recursive.get(),
            documents=True))

    monkeypatch.setattr(application, "_start_scan", scan_now)
    application.var_dir.set(str(folder))
    scan_now()
    application.folder = folder
    yield application
    try:
        window.destroy()
    except tk.TclError:
        pass


def answer(monkeypatch, value):
    asked = []

    def fake_ask(_master, title, heading, message, choices):
        asked.append((heading, choices))
        return value

    monkeypatch.setattr("videoocr.dropping.ask", fake_ask)
    return asked


def names(paths):
    return [p.name for p in paths]


def test_only_dropped_files_in_open_folder(app, monkeypatch):
    asked = answer(monkeypatch, 1)
    app._handle_drop([app.folder / "a3.mp4"])
    assert asked[0][1] == ["Thêm vào các file đang tích", "Chỉ làm 1 file này"]
    assert names(app.merge_order()) == ["a3.mp4"]
    assert Path(app.order[0]).name == "a3.mp4"


def test_add_dropped_file_to_ticked(app, monkeypatch):
    app._toggle_all()                      # bỏ tích hết
    app._toggle_pick(app.order[0])         # tích a1
    answer(monkeypatch, 0)
    app._handle_drop([app.folder / "a3.mp4"])
    assert names(app.merge_order()) == ["a1.mp4", "a3.mp4"]


def test_files_in_another_folder_open_it(app, monkeypatch, tmp_path):
    other = tmp_path / "khac"
    other.mkdir()
    for name in ("b1.mp4", "b2.mp4"):
        (other / name).write_bytes(b"x")
    asked = answer(monkeypatch, 0)
    app._handle_drop([other / "b2.mp4"])
    assert asked[0][1] == ["Mở và làm 1 file này"]
    assert Path(app.var_dir.get()) == other
    assert names(app.merge_order()) == ["b2.mp4"]


def test_folder_drop_asks_then_uses_it(app, monkeypatch, tmp_path):
    other = tmp_path / "khac"
    other.mkdir()
    (other / "c1.mp4").write_bytes(b"x")
    asked = answer(monkeypatch, 0)
    app._handle_drop([other])
    assert asked[0][0] == "Dùng thư mục này?"
    assert Path(app.var_dir.get()) == other
    assert names(app.merge_order()) == ["c1.mp4"]


def test_cancel_changes_nothing(app, monkeypatch, tmp_path):
    other = tmp_path / "khac"
    other.mkdir()
    answer(monkeypatch, None)
    app._handle_drop([other])
    app._handle_drop([app.folder / "a1.mp4"])
    assert Path(app.var_dir.get()) == app.folder
    assert names(app.merge_order()) == ["a1.mp4", "a2.mp4", "a3.mp4"]


def test_text_files_switch_to_documents(app, monkeypatch):
    (app.folder / "bai.txt").write_text("xin chào", encoding="utf-8")
    answer(monkeypatch, 1)
    app._handle_drop([app.folder / "bai.txt"])
    assert app.mode == "docx"
    assert Path(app.order[0]).name == "bai.txt"
    picked = [Path(k).name for k in app.order if k not in app.unpicked]
    assert picked == ["bai.txt"]


def test_refused_while_running(app, monkeypatch, tmp_path):
    asked = answer(monkeypatch, 0)
    app.worker = threading.Thread(target=time.sleep, args=(5,), daemon=True)
    app.worker.start()
    assert app._drop_action(None) == "refuse_drop"
    other = tmp_path / "khac"
    other.mkdir()
    app._handle_drop([other])
    assert not asked
    assert Path(app.var_dir.get()) == app.folder
    assert "Đang chạy" in app.log.get("1.0", "end")
