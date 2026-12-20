"""Hộp thoại khoanh vùng phụ đề trên một khung hình của video."""

from __future__ import annotations

import shutil
import tempfile
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from . import ocr, theme

BOX = (880, 500)          # khung hình hiển thị vừa trong ô này
SHADE = "#000000"


def fit(width: int, height: int, box: tuple[int, int] = BOX) -> tuple[int, int]:
    """Cỡ hiển thị giữ đúng tỉ lệ, vừa trong box, số chẵn cho ffmpeg."""
    scale = min(box[0] / max(width, 1), box[1] / max(height, 1))
    return max(2, int(width * scale) // 2 * 2), max(2, int(height * scale) // 2 * 2)


def to_region(x0: float, y0: float, x1: float, y1: float, width: int, height: int) -> ocr.Region:
    """Hình chữ nhật kéo trên ảnh hiển thị thành vùng theo tỉ lệ khung hình."""
    left, right = sorted((min(max(x0, 0), width), min(max(x1, 0), width)))
    top, bottom = sorted((min(max(y0, 0), height), min(max(y1, 0), height)))
    return ocr.Region.from_list([left / width, top / height,
                                 (right - left) / width, (bottom - top) / height])


class RegionPicker(tk.Toplevel):
    """Kéo chuột khoanh vùng phụ đề. Kết quả nằm ở .result (None nếu huỷ)."""

    def __init__(self, master, video: Path, region: ocr.Region, language: str | None) -> None:
        super().__init__(master, background=theme.SURFACE)
        self.title("Chọn vùng phụ đề")
        self.transient(master)
        self.resizable(False, False)
        self.video = video
        self.language = language
        self.region = region
        self.result: ocr.Region | None = None
        self._work = Path(tempfile.mkdtemp(prefix="videoocr_vung_"))
        self._photo = None
        self._drag = None

        self.native_w, self.native_h, self.duration = ocr.probe_size(video)
        self.view_w, self.view_h = fit(self.native_w, self.native_h)

        body = ttk.Frame(self, style="Card.TFrame", padding=(16, 14, 16, 14))
        body.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)
        body.columnconfigure(0, weight=1)
        ttk.Label(body, style="CardTitle.TLabel", text=video.name).grid(
            row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(body, style="CardHint.TLabel", text=(
            "Kéo thanh trượt tới đoạn đang có phụ đề, rồi kéo chuột khoanh vùng phụ đề. "
            "Khoanh vừa đủ ôm cả hai dòng phụ đề, đừng lấn vào chữ khác trên hình."),
            wraplength=self.view_w, justify="left").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(2, 10))

        self.canvas = tk.Canvas(body, width=self.view_w, height=self.view_h,
                                highlightthickness=0, background="#000000", cursor="crosshair")
        self.canvas.grid(row=2, column=0, columnspan=3)
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._move)
        self.canvas.bind("<ButtonRelease-1>", self._release)

        self.var_time = tk.DoubleVar(value=round(self.duration * 0.3, 1))
        self.slider = ttk.Scale(body, from_=0, to=max(self.duration - 0.5, 0.1),
                                variable=self.var_time, orient="horizontal")
        self.slider.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self.slider.bind("<ButtonRelease-1>", lambda _e: self._load_frame())
        self.var_clock = tk.StringVar()
        ttk.Label(body, textvariable=self.var_clock, style="CardMuted.TLabel").grid(
            row=3, column=2, sticky="e", pady=(10, 0), padx=(10, 0))
        self.var_time.trace_add("write", lambda *_: self._show_clock())

        self.var_read = tk.StringVar(value="")
        ttk.Label(body, textvariable=self.var_read, style="CardMuted.TLabel",
                  wraplength=self.view_w, justify="left").grid(
            row=4, column=0, columnspan=3, sticky="w", pady=(10, 0))

        buttons = ttk.Frame(body, style="OnCard.TFrame")
        buttons.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        buttons.columnconfigure(1, weight=1)
        self.btn_try = ttk.Button(buttons, text="Thử đọc vùng này", style="CardRounded.TButton",
                                  command=self._try_read)
        self.btn_try.grid(row=0, column=0, sticky="w")
        ttk.Button(buttons, text="Vùng mặc định", style="CardRounded.TButton",
                   command=self._reset).grid(row=0, column=2, padx=(0, 8))
        ttk.Button(buttons, text="Huỷ", style="CardRounded.TButton",
                   command=self._cancel).grid(row=0, column=3, padx=(0, 8))
        ttk.Button(buttons, text="Dùng vùng này", style="CardAccent.TButton",
                   command=self._accept).grid(row=0, column=4)

        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _e: self._cancel())
        self.bind("<Return>", lambda _e: self._accept())
        self._show_clock()
        self._load_frame()
        self.grab_set()
        self.focus_set()

    # ----- khung hình -------------------------------------------------------

    def _show_clock(self) -> None:
        at = int(self.var_time.get())
        self.var_clock.set(f"{at // 60}:{at % 60:02d} / {int(self.duration) // 60}:"
                           f"{int(self.duration) % 60:02d}")

    def _load_frame(self) -> None:
        target = self._work / "khung.png"
        try:
            ocr.grab_frame(self.video, self.var_time.get(), target, width=self.view_w)
            self._photo = tk.PhotoImage(file=str(target))
        except (ocr.OCRError, tk.TclError) as exc:
            self.var_read.set(str(exc))
            return
        self.canvas.delete("frame")
        self.canvas.create_image(0, 0, image=self._photo, anchor="nw", tags="frame")
        self.canvas.tag_lower("frame")
        self._draw()

    def _draw(self) -> None:
        """Vẽ khung vùng phụ đề, làm tối phần bên ngoài."""
        self.canvas.delete("region")
        r, w, h = self.region, self.view_w, self.view_h
        x0, y0 = r.x * w, r.y * h
        x1, y1 = (r.x + r.w) * w, (r.y + r.h) * h
        for box in ((0, 0, w, y0), (0, y1, w, h), (0, y0, x0, y1), (x1, y0, w, y1)):
            self.canvas.create_rectangle(*box, fill=SHADE, stipple="gray50", width=0,
                                         tags="region")
        self.canvas.create_rectangle(x0, y0, x1, y1, outline=theme.SIDEBAR_GLOW, width=2,
                                     tags="region")

    # ----- kéo chuột --------------------------------------------------------

    def _press(self, event) -> None:
        self._drag = (event.x, event.y)

    def _move(self, event) -> None:
        if self._drag is None:
            return
        region = to_region(*self._drag, event.x, event.y, self.view_w, self.view_h)
        if region.w * self.view_w >= 4 and region.h * self.view_h >= 4:
            self.region = region
            self._draw()

    def _release(self, event) -> None:
        self._move(event)
        self._drag = None
        self.var_read.set("")

    # ----- nút --------------------------------------------------------------

    def _reset(self) -> None:
        self.region = ocr.Region()
        self._draw()

    def _try_read(self) -> None:
        """Đọc thử vùng đang khoanh trên khung hình hiện tại, ở luồng riêng."""
        if not ocr.available():
            self.var_read.set("Chưa cài RapidOCR. " + ocr.INSTALL_HINT)
            return
        self.btn_try.state(["disabled"])
        self.var_read.set("Đang đọc thử...")
        region, at, video, language = self.region, self.var_time.get(), self.video, self.language

        def work() -> None:
            try:
                import cv2
                full = ocr.grab_frame(video, at, self._work / "goc.png",
                                      width=min(self.native_w, 1920) // 2 * 2)
                image = cv2.imread(str(full))
                height, width = image.shape[:2]
                cx, cy, cw, ch = region.crop(width, height)
                # Một ảnh thì CPU đọc trong tích tắc; dựng GPU mất vài giây.
                reader = ocr.SubtitleReader(language, device="cpu")
                text = reader.read_image(image[cy:cy + ch, cx:cx + cw])
                message = f"Đọc được: {text}" if text else (
                    "Không thấy phụ đề trong vùng này ở khung hình hiện tại.")
            except Exception as exc:  # báo lên hộp thoại thay vì im lặng
                message = f"Đọc thử không được: {exc}"
            try:
                self.after(0, lambda: self._show_read(message))
            except (RuntimeError, tk.TclError):
                pass                    # hộp thoại đã đóng trước khi đọc xong

        threading.Thread(target=work, daemon=True).start()

    def _show_read(self, message: str) -> None:
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        self.var_read.set(message)
        self.btn_try.state(["!disabled"])

    def _accept(self) -> None:
        self.result = self.region
        self._close()

    def _cancel(self) -> None:
        self.result = None
        self._close()

    def _close(self) -> None:
        self.grab_release()
        self.destroy()
        shutil.rmtree(self._work, ignore_errors=True)


def pick_region(master, video: Path, region: ocr.Region,
                language: str | None) -> ocr.Region | None:
    """Mở hộp thoại, chờ người dùng chọn xong. None nếu huỷ."""
    dialog = RegionPicker(master, video, region, language)
    master.wait_window(dialog)
    return dialog.result
