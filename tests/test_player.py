"""Trình phát video: tải libmpv, và khung video khi chưa có trình phát."""

import io
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from videoocr import player
from videoocr.player import InstallError, clock, pick_asset

RELEASE = {"assets": [
    {"name": "mpv-dev-aarch64-20261210-git-afd386480c.7z", "browser_download_url": "https://x/a", "size": 1},
    {"name": "mpv-dev-x86_64-v3-20261210-git-afd386480c.7z", "browser_download_url": "https://x/v3",
     "size": 2},
    {"name": "mpv-dev-x86_64-20261210-git-afd386480c.7z", "browser_download_url": "https://x/ok",
     "size": 3},
    {"name": "mpv-x86_64-20261210-git-afd386480c.7z", "browser_download_url": "https://x/app", "size": 4},
]}


def test_clock():
    assert clock(None) == "00:00"
    assert clock(83.9) == "01:23"
    assert clock(3661) == "1:01:01"


def test_pick_plain_x86_64_dev_package():
    assert pick_asset(RELEASE) == ("https://x/ok", "mpv-dev-x86_64-20261210-git-afd386480c.7z", 3)


def test_pick_fails_without_package():
    with pytest.raises(InstallError):
        pick_asset({"assets": RELEASE["assets"][:2]})


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def test_install_downloads_and_places_dll(tmp_path, monkeypatch):
    monkeypatch.setattr(player, "_BUNDLED_BIN", tmp_path / "bin")
    payload = b"x" * (3 << 20)
    asked = []

    def opener(request, timeout):
        asked.append(request.full_url)
        if request.full_url == player.RELEASES:
            return FakeResponse(json.dumps(RELEASE).encode())
        return FakeResponse(payload)

    def fake_extract(archive, dest):
        assert archive.read_bytes() == payload
        (dest / player.DLL_NAME).write_bytes(b"dll")
        return dest / player.DLL_NAME

    monkeypatch.setattr(player, "extract", fake_extract)
    progress = []
    path = player.install(progress=lambda done, total: progress.append(done), opener=opener)
    assert path == tmp_path / "bin" / player.DLL_NAME and path.read_bytes() == b"dll"
    assert asked == [player.RELEASES, "https://x/ok"]
    assert progress == [1 << 20, 2 << 20, 3 << 20]


def test_install_cleans_up_when_extract_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(player, "_BUNDLED_BIN", tmp_path / "bin")
    def mkdtemp(prefix):
        (tmp_path / "work").mkdir()
        return str(tmp_path / "work")

    monkeypatch.setattr(player.tempfile, "mkdtemp", mkdtemp)

    def opener(request, timeout):
        if request.full_url == player.RELEASES:
            return FakeResponse(json.dumps(RELEASE).encode())
        return FakeResponse(b"x")

    def broken(archive, dest):
        raise InstallError("hỏng")

    monkeypatch.setattr(player, "extract", broken)
    with pytest.raises(InstallError):
        player.install(opener=opener)
    assert not (tmp_path / "work").exists()
    assert not (tmp_path / "bin" / player.DLL_NAME).exists()


@pytest.mark.skipif(os.name != "nt", reason="tar của Windows")
def test_extract_with_windows_tar(tmp_path):
    tar = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"
    source = tmp_path / "src"
    source.mkdir()
    (source / player.DLL_NAME).write_bytes(b"dll")
    (source / "khac.txt").write_text("x")
    archive = tmp_path / "pack.7z"
    made = subprocess.run([str(tar), "-c", "--format", "7zip", "-f", str(archive),
                           "-C", str(source), player.DLL_NAME, "khac.txt"],
                          capture_output=True)
    if made.returncode != 0:
        pytest.skip("tar của máy này không tạo được 7z")
    out = tmp_path / "out"
    out.mkdir()
    assert player.extract(archive, out).read_bytes() == b"dll"
    assert not (out / "khac.txt").exists()


def test_main_skips_when_installed(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(player, "_BUNDLED_BIN", tmp_path)
    (tmp_path / player.DLL_NAME).write_bytes(b"dll")
    monkeypatch.setattr(player, "install", lambda **_: pytest.fail("không được tải lại"))
    assert player.main(["--install"]) == 0
    assert "san sang" in capsys.readouterr().out


def test_main_reports_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(player, "_BUNDLED_BIN", tmp_path)

    def boom(**_):
        raise InstallError("mất mạng")

    monkeypatch.setattr(player, "install", boom)
    assert player.main(["--install"]) == 1
    assert "mất mạng" in capsys.readouterr().out


tk = pytest.importorskip("tkinter")


@pytest.fixture
def window():
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("không có màn hình để dựng cửa sổ")
    from videoocr import theme
    fonts = theme.apply(root)
    yield root, fonts
    try:
        root.destroy()
    except tk.TclError:
        pass


def test_pane_without_player_offers_download(window, tmp_path):
    root, fonts = window
    pane = player.VideoPane(root, fonts)
    pane.pack()
    pane.load(tmp_path / "a.mp4", None)
    assert pane.player is None
    assert "Chưa có trình phát" in pane.var_notice.get()
    assert pane.btn_install.winfo_manager() == "pack"
    assert not pane.playing() and pane.position() == 0.0
    pane.toggle()
    pane.seek(5)          # không có trình phát thì không làm gì, không lỗi


@pytest.mark.real_player
@pytest.mark.skipif(not player.available(), reason="máy chưa có libmpv")
def test_real_player_loads_and_seeks(window, tmp_path):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("không có ffmpeg để dựng video mẫu")
    video = tmp_path / "mau.mp4"
    subprocess.run([ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i",
                    "testsrc2=size=320x180:rate=25:duration=6", "-pix_fmt", "yuv420p",
                    str(video)], check=True)
    sub = tmp_path / "mau.srt"
    sub.write_text("1\n00:00:01,000 --> 00:00:03,000\nxin chào\n", encoding="utf-8")
    root, fonts = window
    seen = []
    pane = player.VideoPane(root, fonts, on_time=seen.append)
    pane.pack(fill="x")
    root.geometry("360x320")
    root.update()
    pane.load(video, sub)
    import time
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and not (pane.player and pane.player.duration):
        root.update()
        time.sleep(0.05)
    assert pane.player.duration == pytest.approx(6, abs=0.2)
    assert not pane.playing()
    pane.seek(4.0)
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline and pane.position() < 3.9:
        root.update()
        time.sleep(0.05)
    assert pane.position() == pytest.approx(4.0, abs=0.2)
    subs = [t for t in pane.player.track_list if t.get("type") == "sub"]
    assert len(subs) == 1
    pane.set_volume(30, True)
    assert pane.player.volume == 30 and pane.player.mute is True
    pane.destroy()
    assert pane.player is None


def test_volume_and_mute_without_player(window):
    root, fonts = window
    changes = []
    pane = player.VideoPane(root, fonts, volume=50, muted=False,
                            on_volume=lambda v, m: changes.append((v, m)))
    pane.pack()
    pane.toggle_mute()
    assert pane.muted and changes[-1] == (50, True)
    pane._on_volume_drag("70.4")          # kéo lên thì bỏ tắt tiếng
    assert (pane.volume, pane.muted) == (70, False) and changes[-1] == (70, False)

    class Wheel:
        delta = -120

    for _ in range(20):
        pane._on_wheel(Wheel())
    assert pane.volume == 0               # không xuống dưới 0
    pane.set_volume(130)
    assert pane.volume == 100             # không quá 100
    count = len(changes)
    pane.set_volume(40, True)             # đặt từ ngoài vào thì không báo ngược ra
    assert len(changes) == count and pane.var_volume.get() == 40 and pane.muted
