"""Phát video ngay trong app bằng libmpv.

setup.bat tải libmpv-2.dll (bản dựng của shinchiro trên GitHub, khoảng 30 MB) về
thư mục bin\\ cạnh app. Thiếu DLL thì khung video hiện nút tải, phần còn lại của
app vẫn chạy bình thường.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
import urllib.request
from importlib.util import find_spec
from pathlib import Path
from tkinter import ttk

from . import rounded, theme
from .audio import _BUNDLED_BIN

DLL_NAME = "libmpv-2.dll"
RELEASES = "https://api.github.com/repos/shinchiro/mpv-winbuild-cmake/releases/latest"
# Bản x86_64 thường; bỏ bản -v3 (cần CPU đời mới) và bản aarch64, i686.
ASSET = re.compile(r"^mpv-dev-x86_64-\d{8}-git-[0-9a-f]+\.7z$")
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


class InstallError(RuntimeError):
    pass


def clock(seconds: float | None) -> str:
    seconds = int(max(seconds or 0, 0))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def dll_path() -> Path:
    return _BUNDLED_BIN / DLL_NAME


def available() -> bool:
    return dll_path().is_file() and find_spec("mpv") is not None


_mpv = None


def load_mpv():
    """Nạp python-mpv. Phải thêm bin\\ vào PATH trước, vì nó tìm DLL lúc import."""
    global _mpv
    if _mpv is None:
        folder = str(_BUNDLED_BIN)
        os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory") and _BUNDLED_BIN.is_dir():
            os.add_dll_directory(folder)
        import mpv
        _mpv = mpv
    return _mpv


# ----- tải libmpv ------------------------------------------------------------

def pick_asset(release: dict) -> tuple[str, str, int]:
    for asset in release.get("assets", []):
        if ASSET.match(asset.get("name", "")):
            return asset["browser_download_url"], asset["name"], int(asset.get("size", 0))
    raise InstallError("Bản phát hành mới nhất của libmpv không có gói x86_64.")


def extract(archive: Path, dest: Path) -> Path:
    """Lấy libmpv-2.dll ra khỏi gói .7z. tar của Windows 11 đọc được 7z."""
    tar = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"
    if tar.is_file():
        subprocess.run([str(tar), "-xf", str(archive), "-C", str(dest), DLL_NAME],
                       capture_output=True, creationflags=NO_WINDOW)
        if (dest / DLL_NAME).is_file():
            return dest / DLL_NAME
    try:
        import py7zr
    except ImportError:
        raise InstallError("Không giải nén được gói .7z: tar của Windows không đọc được. "
                           "Chạy \".venv\\Scripts\\pip install py7zr\" rồi thử lại.") from None
    with py7zr.SevenZipFile(archive) as packed:
        packed.extract(path=dest, targets=[DLL_NAME])
    if not (dest / DLL_NAME).is_file():
        raise InstallError(f"Trong gói không có {DLL_NAME}.")
    return dest / DLL_NAME


def install(progress=None, opener=urllib.request.urlopen) -> Path:
    """Tải libmpv-2.dll về bin\\. progress(đã tải, tổng) được gọi theo từng MB."""
    headers = {"User-Agent": "VideoOCR", "Accept": "application/vnd.github+json"}
    with opener(urllib.request.Request(RELEASES, headers=headers), timeout=30) as response:
        release = json.load(response)
    url, name, size = pick_asset(release)
    work = Path(tempfile.mkdtemp(prefix="videoocr_mpv_"))
    try:
        archive = work / name
        request = urllib.request.Request(url, headers={"User-Agent": "VideoOCR"})
        with opener(request, timeout=60) as response, open(archive, "wb") as out:
            done = 0
            while True:
                chunk = response.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, size)
        dll = extract(archive, work)
        _BUNDLED_BIN.mkdir(parents=True, exist_ok=True)
        shutil.move(str(dll), str(dll_path()))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return dll_path()


# ----- khung video -----------------------------------------------------------

class VideoPane(ttk.Frame):
    """Màn hình mpv và một hàng nút: phát/dừng, thanh tua, giờ, Mở to.

    fill=False: màn hình cao vừa theo tỉ lệ video, không quá max_height (dùng ở
    cột phải). fill=True: màn hình chiếm hết chỗ (cửa sổ Mở to).
    """

    def __init__(self, master, fonts: dict, *, fill: bool = False, max_height: int = 230,
                 sub_scale: float = 1.0, on_time=None, on_expand=None,
                 volume: int = 80, muted: bool = False, on_volume=None) -> None:
        super().__init__(master, style="OnCard.TFrame")
        self.fill, self.max_height, self.sub_scale = fill, max_height, sub_scale
        self.on_time = on_time
        self.on_volume = on_volume          # on_volume(âm lượng, tắt tiếng) khi người dùng đổi
        self.volume, self.muted = max(0, min(100, int(volume))), bool(muted)
        self.player = None
        self.video: Path | None = None
        self.sub: Path | None = None
        self._dragging = False
        self._job: str | None = None
        self._aspect = 16 / 9
        self._limit = max_height
        self.columnconfigure(0, weight=1)

        self.screen = tk.Frame(self, background="#000000", height=150, highlightthickness=0)
        self.screen.grid(row=0, column=0, sticky="nsew")
        if fill:
            self.rowconfigure(0, weight=1)
        else:
            self.screen.grid_propagate(False)
        self.screen.bind("<Configure>", self._on_resize)
        self.bind("<Configure>", lambda _e: self._fit())
        self.notice = tk.Frame(self.screen, background="#000000")
        self.var_notice = tk.StringVar()
        tk.Label(self.notice, textvariable=self.var_notice, background="#000000",
                 foreground="#D9E2E0", font=(fonts["ui"], theme.SIZE_HINT),
                 wraplength=220, justify="center").pack(padx=10, pady=(0, 6))
        self.btn_install = ttk.Button(self.notice, text="Tải trình phát (30 MB)",
                                      style="CardRounded.TButton", command=self._install)

        # Hàng trên: thanh tua và giờ. Hàng dưới: các nút. Cột phải hẹp, dồn một hàng
        # thì tràn.
        seek_row = ttk.Frame(self, style="OnCard.TFrame")
        seek_row.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        seek_row.columnconfigure(0, weight=1)
        self.var_seek = tk.DoubleVar(value=0.0)
        self.seek_bar = ttk.Scale(seek_row, from_=0, to=1000, variable=self.var_seek,
                                  orient="horizontal", style="Seek.Horizontal.TScale")
        self.seek_bar.grid(row=0, column=0, sticky="ew")
        self.seek_bar.bind("<ButtonPress-1>", self._drag_start)
        self.seek_bar.bind("<ButtonRelease-1>", self._drag_end)
        self.var_time = tk.StringVar(value="00:00")
        ttk.Label(seek_row, textvariable=self.var_time, style="CardHint.TLabel").grid(
            row=0, column=1, padx=(8, 0))

        bar = ttk.Frame(self, style="OnCard.TFrame")
        bar.grid(row=2, column=0, sticky="ew", pady=(2, 0))
        bar.columnconfigure(3, weight=1)
        self.btn_play = ttk.Button(bar, text="▶", width=3, style="Quiet.TButton",
                                   command=self.toggle)
        self.btn_play.grid(row=0, column=0)
        self.btn_mute = ttk.Button(bar, style="Quiet.TButton", command=self.toggle_mute)
        self.btn_mute.grid(row=0, column=1, padx=(2, 0))
        self.var_volume = tk.DoubleVar(value=self.volume)
        self.volume_bar = ttk.Scale(bar, from_=0, to=100, variable=self.var_volume,
                                    orient="horizontal", length=72,
                                    style="Seek.Horizontal.TScale", command=self._on_volume_drag)
        self.volume_bar.grid(row=0, column=2, padx=(0, 2))
        for widget in (self.btn_mute, self.volume_bar):
            widget.bind("<MouseWheel>", self._on_wheel)
        if on_expand is not None:
            ttk.Button(bar, text="Mở to", width=6, style="Quiet.TButton",
                       command=on_expand).grid(row=0, column=4)
        self._mute_look()

    # ----- mpv ------------------------------------------------------------

    def _ensure(self) -> bool:
        if self.player is not None:
            return True
        if not available():
            self._notice("Chưa có trình phát video.", install=True)
            return False
        try:
            mpv = load_mpv()
            self.update_idletasks()
            self.player = mpv.MPV(
                wid=str(self.screen.winfo_id()), pause=True, keep_open="yes", idle="yes",
                osc=False, input_default_bindings=False, input_vo_keyboard=False,
                sub_auto="no", sub_scale=self.sub_scale, hwdec="auto-safe",
                audio_display="no")
        except Exception as exc:          # DLL hỏng, thiếu thư viện hệ thống...
            self.player = None
            self._notice(f"Không mở được trình phát: {exc}", install=False)
            return False
        self.notice.place_forget()
        self._apply_volume()
        self._tick()
        return True

    def load(self, video: Path, sub: Path | None, start: float | None = None,
             play: bool | None = None) -> None:
        """Mở video và đặt phụ đề.

        Video mới thì dừng sẵn ở start (mặc định đầu video) trừ khi play=True.
        Cùng video thì chỉ đổi phụ đề; start, play để None thì giữ nguyên chỗ đang
        xem và đang phát hay dừng (file vừa dịch xong không làm video khựng lại).
        """
        if not self._ensure():
            return
        try:
            if self.video != video:
                options = {"start": f"{start or 0.0:.3f}"}
                if sub is not None:
                    options["sub_files"] = str(sub)
                self.player.pause = not play
                self.player.loadfile(str(video), "replace", **options)
                self.video, self.sub = video, sub
                self._aspect = 16 / 9
                return
            if sub != self.sub:
                self.set_sub(sub)
            if start is not None:
                self.seek(start)
            if play is not None:
                self.player.pause = not play
        except Exception as exc:
            self._notice(f"Không phát được {video.name}: {exc}", install=False)

    def set_sub(self, sub: Path | None) -> None:
        if self.player is None:
            return
        try:
            for track in self.player.track_list:
                if track.get("type") == "sub":
                    self.player.command("sub-remove", track["id"])
            if sub is not None:
                self.player.sub_add(str(sub), "select")
        except Exception:
            pass
        self.sub = sub

    def unload(self) -> None:
        if self.player is not None:
            try:
                self.player.command("stop")
            except Exception:
                pass
        self.video, self.sub = None, None
        self.var_time.set("00:00")
        self.var_seek.set(0)

    def playing(self) -> bool:
        try:
            return self.player is not None and self.video is not None and not self.player.pause
        except Exception:
            return False

    def position(self) -> float:
        try:
            return float(self.player.time_pos or 0.0) if self.player is not None else 0.0
        except Exception:
            return 0.0

    def seek(self, seconds: float) -> None:
        if self.player is None or self.video is None:
            return
        try:
            self.player.seek(max(seconds, 0.0), "absolute", "exact")
        except Exception:
            pass

    def toggle(self) -> None:
        if self.player is None or self.video is None:
            return
        try:
            if self.player.eof_reached:
                self.player.seek(0, "absolute")
            self.player.pause = not self.player.pause
        except Exception:
            pass

    # ----- âm lượng -------------------------------------------------------

    def set_volume(self, volume: float | None = None, muted: bool | None = None,
                   notify: bool = False) -> None:
        if volume is not None:
            self.volume = max(0, min(100, int(round(volume))))
            self.var_volume.set(self.volume)
        if muted is not None:
            self.muted = bool(muted)
        self._apply_volume()
        self._mute_look()
        if notify and self.on_volume is not None:
            self.on_volume(self.volume, self.muted)

    def toggle_mute(self) -> None:
        self.set_volume(muted=not self.muted, notify=True)

    def _on_volume_drag(self, value) -> None:
        volume = int(round(float(value)))
        if volume == self.volume and not self.muted:
            return
        # Kéo âm lượng lên là muốn nghe: bỏ tắt tiếng luôn.
        self.set_volume(volume, muted=False if volume > 0 else None, notify=True)

    def _on_wheel(self, event) -> str:
        step = 5 if event.delta > 0 else -5
        self.set_volume(self.volume + step, muted=False if step > 0 else None, notify=True)
        return "break"

    def _apply_volume(self) -> None:
        if self.player is None:
            return
        try:
            self.player.volume = self.volume
            self.player.mute = self.muted
        except Exception:
            pass

    def _mute_look(self) -> None:
        silent = self.muted or self.volume == 0
        self._speaker = rounded.speaker_image(16, theme.ACCENT, theme.PANEL, silent)
        self.btn_mute.configure(image=self._speaker)

    def pause(self) -> None:
        if self.player is not None:
            try:
                self.player.pause = True
            except Exception:
                pass

    def destroy(self) -> None:
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        if self.player is not None:
            player, self.player = self.player, None
            try:
                player.terminate()
            except Exception:
                pass
        super().destroy()

    # ----- giao diện -------------------------------------------------------

    def _notice(self, message: str, install: bool) -> None:
        self.var_notice.set(message)
        if install:
            self.btn_install.pack()
        else:
            self.btn_install.pack_forget()
        self.notice.place(relx=0.5, rely=0.5, anchor="center")

    def _install(self) -> None:
        self.btn_install.state(["disabled"])
        self.var_notice.set("Đang tải trình phát…")

        def report(done: int, total: int) -> None:
            text = f"Đang tải trình phát… {done >> 20}/{max(total, done) >> 20} MB"
            self.after(0, lambda: self.var_notice.set(text))

        def work() -> None:
            try:
                install(progress=report)
                message = None
            except Exception as exc:
                message = f"Tải không được: {exc}"
            self.after(0, lambda: self._installed(message))

        threading.Thread(target=work, daemon=True).start()

    def _installed(self, error: str | None) -> None:
        self.btn_install.state(["!disabled"])
        if error:
            self._notice(error, install=True)
            return
        self.notice.place_forget()
        video, sub = self.video, self.sub
        self.video = None
        if video is not None and self._ensure():
            self.load(video, sub)

    def _on_resize(self, event) -> None:
        for child in self.notice.winfo_children():
            if isinstance(child, tk.Label):
                child.configure(wraplength=max(event.width - 30, 120))

    def limit_height(self, pixels: int) -> None:
        """Cột phải còn bao nhiêu chỗ thì màn hình cao tối đa bấy nhiêu."""
        self._limit = max(80, min(self.max_height, pixels))
        self._fit()

    def _fit(self) -> None:
        if self.fill:
            return
        width = max(self.screen.winfo_width(), self.winfo_width())
        if width <= 1:
            return                      # chưa hiện lên, chưa đo được
        height = int(min(self._limit, max(80, width / self._aspect)))
        if abs(int(self.screen.cget("height")) - height) > 1:
            self.screen.configure(height=height)

    def _drag_start(self, _event) -> None:
        self._dragging = True

    def _drag_end(self, _event) -> None:
        self._dragging = False
        try:
            duration = float(self.player.duration or 0) if self.player else 0
        except Exception:
            duration = 0
        if duration:
            self.seek(self.var_seek.get() / 1000 * duration)

    def _tick(self) -> None:
        self._job = None
        if self.player is None:
            return
        try:
            now = self.player.time_pos
            duration = self.player.duration
            paused = self.player.pause
            width, height = self.player.width, self.player.height
        except Exception:
            now = duration = width = height = None
            paused = True
        if self.video is not None and width and height:
            aspect = width / height
            if abs(aspect - self._aspect) > 0.01:
                self._aspect = aspect
                self._fit()
        self.btn_play.configure(text="▶" if paused or self.video is None else "❚❚")
        if self.video is not None and duration:
            if not self._dragging:
                self.var_seek.set((now or 0) / duration * 1000)
            self.var_time.set(f"{clock(now)} / {clock(duration)}")
        if self.on_time is not None and now is not None and self.video is not None:
            self.on_time(float(now))
        self._job = self.after(200, self._tick)


def main(argv: list[str]) -> int:
    if "--install" not in argv:
        print("python -m videoocr.player --install    tai libmpv ve bin\\")
        return 2
    if dll_path().is_file():
        print("[OK] Trinh phat video da san sang.")
        return 0
    print("[..] Dang tai trinh phat video (libmpv, khoang 30 MB)")
    shown = [-1]

    def report(done: int, total: int) -> None:
        step = done * 10 // max(total, 1)
        if step != shown[0]:
            shown[0] = step
            print(f"     {done >> 20}/{total >> 20} MB")

    try:
        install(progress=report)
    except Exception as exc:
        print(f"[!] Khong tai duoc trinh phat video: {exc}")
        print("    App van chay, chi khong xem video trong khung Xem truoc duoc.")
        return 1
    print("[OK] Da tai trinh phat video.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
