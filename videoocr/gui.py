"""Cửa sổ điều khiển.

Phần xử lý nặng chạy ở thread riêng và đẩy sự kiện qua queue; cửa sổ chỉ đọc
queue định kỳ. Nhờ vậy giao diện không bị đơ trong lúc nhận dạng.

Bố cục ba cột:

* **Thanh bên** chọn chế độ (Phụ đề / Văn bản), hiện các bước quy trình của
  chế độ đó - bước đang chạy sáng lên - và dẫn tới hai trang cài đặt.
* **Cột giữa** là trang đang mở. Trang chế độ gồm một thẻ tuỳ chọn ngắn và
  bảng danh sách video, thứ người dùng nhìn suốt hàng giờ. Nhật ký nằm dưới
  cùng, ranh giới kéo được bằng chuột.
* **Thẻ Tiến độ** bên phải, kèm nút hành động chính.

Cài đặt ít khi đổi (model Whisper, API key, hướng dẫn cho AI) dời hẳn sang
trang riêng, để trang chế độ không phải gập mở khung nào cho vừa màn hình.
"""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import dropping, pipeline, rounded, theme
from . import ocr as ocr_mod
from . import separator as separator_mod
from . import speakers as speakers_mod
from .preview import Preview
from .region_picker import pick_region
from .config import (
    CHINESE_VARIANTS,
    COMPUTE_TYPES,
    DEFAULT_GEMINI_MODEL,
    ENGLISH_ONLY_MODELS,
    LANGUAGES,
    MODELS,
    PROMPT_PRESETS,
    Settings,
    default_model_dir,
    model_advice,
    resolve_model_dir,
)
from .merger import MergeCancelled, default_output, inspect, merge
from .scanner import Entry, format_size, has_subtitle, scan_entries
from .localllm import DEFAULT_URL as LOCAL_URL
from .localllm import check_server, list_local_models
from .translator import SUGGESTED_MODELS, check_key, fetch_models

POLL_INTERVAL_MS = 100
PICKED, UNPICKED = "☑", "☐"      # chỉ dùng trong lời nhắn
PICK_WIDTH = 50                  # cột đầu: ô tích + chấm trạng thái
SIDEBAR_WIDTH = 232
PROGRESS_WIDTH = 296

TODO = "Chưa có"
FROM_DOCX = "Dùng .docx"
HAVE = "Đã có"
GONE = "Đã xoá"
NONE = "—"      # chưa từng có, hoặc phụ đề do nơi khác làm

# Hai cột trạng thái của từng chế độ: (khoá ô, tiêu đề cột).
COLUMNS = {
    "srt": (("stt", "Nguyên ngữ .stt"), ("srt", "Phụ đề .srt")),
    "docx": (("txt", "Bản thô .txt"), ("docx", "Tài liệu .docx")),
}

PAGES = {
    "srt": ("Phụ đề",
            "Nhận dạng lời thoại thành file .srt nằm cạnh từng video, "
            "có thể dịch sang tiếng Việt."),
    "docx": ("Văn bản",
             "Chép lời video ra .txt, để AI sửa chính tả và chia đoạn, rồi xuất "
             ".docx có trang tóm tắt ý chính ở cuối."),
    "asr": ("Nhận dạng giọng nói",
            "Model Whisper và phần cứng. Dùng chung cho cả hai chế độ."),
    "gemini": ("Mô hình AI",
               "Gemini hoặc LLM chạy trên máy (LM Studio, Ollama), và lời dặn cho AI. "
               "Dùng để dịch phụ đề và biên tập văn bản."),
}

START_LABEL = {"srt": "Tạo phụ đề", "docx": "Tạo tài liệu"}


def mask_key(key: str) -> str:
    """AIzaSyDhE2...RKGI1R1s -> AIza••••••••1R1s"""
    if len(key) <= 8:
        return "•" * len(key)
    return key[:4] + "•" * min(len(key) - 8, 24) + key[-4:]


def _shorten(text: str, limit: int) -> str:
    """Cắt ở giữa để còn thấy cả đầu lẫn đuôi - thường là số tập."""
    if len(text) <= limit:
        return text
    keep = limit - 1
    return text[: keep // 2] + "…" + text[-(keep - keep // 2):]


# Nguồn chữ của chế độ phụ đề: (nhãn, mã trong cấu hình).
SOURCES = [("Giọng nói (Whisper)", "speech"), ("Chữ in trên hình (OCR)", "ocr")]


def steps_for(mode: str, translate: bool, summary: bool,
              magazine: bool = False, source: str = "speech") -> list[tuple[str, str, bool]]:
    """Các bước quy trình của một chế độ: (khoá, nhãn, có chạy không)."""
    if mode == "docx":
        return [
            ("scan", "Quét thư mục", True),
            ("transcribe", "Nhận dạng lời nói", True),
            ("txt", "Tách bản thô .txt", True),
            ("edit", "AI biên tập, dàn trang" if magazine
             else "AI sửa chính tả, chia đoạn", True),
            ("summary", "Tóm tắt ý chính", summary),
            ("docx", "Xuất file .docx", True),
        ]
    if mode == "speakers":
        return [
            ("scan", "Tìm phụ đề có sẵn", True),
            ("speakers", "Nhận người nói", True),
        ]
    return [
        ("scan", "Quét thư mục", True),
        ("transcribe", "Đọc chữ trên hình" if source == "ocr" else "Nhận dạng lời nói", True),
        ("translate", "Dịch sang tiếng Việt", translate),
        ("srt", "Ghi phụ đề .srt", True),
    ]


# ===== thanh bên ===========================================================

class NavItem(tk.Frame):
    """Một dòng điều hướng trên thanh bên: vạch chọn, tên, dòng mô tả nhỏ."""

    def __init__(self, master, text: str, detail: str, fonts: dict, command) -> None:
        super().__init__(master, background=theme.SIDEBAR, cursor="hand2",
                         takefocus=1, highlightthickness=1,
                         highlightbackground=theme.SIDEBAR,
                         highlightcolor=theme.SIDEBAR_GLOW)
        self.command = command
        self.active = False
        self.columnconfigure(1, weight=1)

        self.bar = tk.Frame(self, width=3, background=theme.SIDEBAR)
        self.bar.grid(row=0, column=0, rowspan=2, sticky="ns")
        self.title = tk.Label(self, text=text, anchor="w", background=theme.SIDEBAR,
                              foreground=theme.SIDEBAR_TEXT,
                              font=(fonts["ui"], theme.SIZE_BODY + 1))
        self.title.grid(row=0, column=1, sticky="ew", padx=(13, 10), pady=(6, 0))
        self.detail = tk.Label(self, text=detail, anchor="w", background=theme.SIDEBAR,
                               foreground=theme.SIDEBAR_MUTED,
                               font=(fonts["ui"], theme.SIZE_HINT))
        self.detail.grid(row=1, column=1, sticky="ew", padx=(13, 10), pady=(0, 6))

        for widget in (self, self.title, self.detail):
            widget.bind("<Button-1>", lambda _e: self.command())
            widget.bind("<Enter>", lambda _e: self._paint(hover=True))
            widget.bind("<Leave>", lambda _e: self._paint())
        self.bind("<Return>", lambda _e: self.command())
        self.bind("<space>", lambda _e: self.command())

    def set_active(self, value: bool) -> None:
        self.active = value
        self._paint()

    def _paint(self, hover: bool = False) -> None:
        if self.active:
            fill = theme.SIDEBAR_ACTIVE
        elif hover:
            fill = theme.SIDEBAR_HOVER
        else:
            fill = theme.SIDEBAR
        for widget in (self, self.title, self.detail):
            widget.configure(background=fill)
        self.configure(highlightbackground=fill)
        self.bar.configure(background=theme.SIDEBAR_GLOW if self.active else fill)


class Sidebar(tk.Frame):
    """Điều hướng và quy trình. Quy trình là chỗ duy nhất được phép nổi bật."""

    def __init__(self, master, fonts: dict, on_nav) -> None:
        super().__init__(master, background=theme.SIDEBAR, width=SIDEBAR_WIDTH)
        self.grid_propagate(False)
        self.pack_propagate(False)
        self.columnconfigure(0, weight=1)
        self.fonts = fonts
        self.items: dict[str, NavItem] = {}

        brand = tk.Frame(self, background=theme.SIDEBAR)
        brand.grid(row=0, column=0, sticky="ew", padx=18, pady=(18, 8))
        tk.Label(brand, text="VideoOCR", background=theme.SIDEBAR,
                 foreground=theme.SIDEBAR_TEXT, anchor="w",
                 font=(fonts["display"], 17)).pack(anchor="w")
        tk.Label(brand, text="Lời nói trong video thành chữ", background=theme.SIDEBAR,
                 foreground=theme.SIDEBAR_MUTED, anchor="w",
                 font=(fonts["ui"], theme.SIZE_HINT)).pack(anchor="w", pady=(2, 0))

        row = self._group(1, "Chế độ")
        for key, title, detail in (("srt", "Phụ đề", "video thành .srt"),
                                   ("docx", "Văn bản", "video thành .docx")):
            item = NavItem(self, title, detail, fonts, lambda k=key: on_nav(k))
            item.grid(row=row, column=0, sticky="ew")
            self.items[key] = item
            row += 1

        self._group(row, "Quy trình")
        self.steps_box = tk.Frame(self, background=theme.SIDEBAR)
        self.steps_box.grid(row=row + 1, column=0, sticky="ew", padx=(18, 12))
        self.step_rows: list[tuple[str, tk.Label, tk.Label, bool]] = []

        self.rowconfigure(row + 2, weight=1)
        row = self._group(row + 3, "Cài đặt")
        for key, title, detail in (("asr", "Nhận dạng giọng nói", "model, card đồ hoạ"),
                                   ("gemini", "Mô hình AI", "Gemini hoặc LM Studio")):
            item = NavItem(self, title, detail, fonts, lambda k=key: on_nav(k))
            item.grid(row=row, column=0, sticky="ew")
            self.items[key] = item
            row += 1
        tk.Frame(self, height=14, background=theme.SIDEBAR).grid(row=row, column=0)

    def _group(self, row: int, title: str) -> int:
        tk.Label(self, text=title, background=theme.SIDEBAR, anchor="w",
                 foreground=theme.SIDEBAR_MUTED,
                 font=(self.fonts["ui"], theme.SIZE_HINT, "bold")).grid(
            row=row, column=0, sticky="ew", padx=18, pady=(12, 4))
        return row + 1

    def set_page(self, page: str, mode: str) -> None:
        """Sáng mục đang mở. Ở trang cài đặt, chế độ đang dùng vẫn giữ vạch chọn
        mờ để người dùng biết nút Bắt đầu sẽ chạy chế độ nào."""
        for key, item in self.items.items():
            item.set_active(key == page)
        if page not in ("srt", "docx"):
            self.items[mode].bar.configure(background=theme.SIDEBAR_MUTED)

    def set_steps(self, steps: list[tuple[str, str, bool]]) -> None:
        for child in self.steps_box.winfo_children():
            child.destroy()
        self.step_rows = []
        for number, (key, label, enabled) in enumerate(steps, start=1):
            mark = tk.Label(self.steps_box, text=str(number), width=2, anchor="w",
                            background=theme.SIDEBAR,
                            font=(self.fonts["display"], theme.SIZE_BODY))
            mark.grid(row=number, column=0, sticky="w", pady=2)
            text = label if enabled else f"{label} (tắt)"
            name = tk.Label(self.steps_box, text=text, anchor="w",
                            background=theme.SIDEBAR,
                            font=(self.fonts["ui"], theme.SIZE_BODY))
            name.grid(row=number, column=1, sticky="w", padx=(6, 0), pady=2)
            self.step_rows.append((key, mark, name, enabled))
        self.show_progress(None, "idle")

    def show_progress(self, current: str | None, state: str) -> None:
        """``state``: idle (chưa chạy), run (đang ở bước ``current``), done."""
        keys = [key for key, *_ in self.step_rows]
        position = keys.index(current) if current in keys else -1
        for index, (key, mark, name, enabled) in enumerate(self.step_rows):
            number = str(index + 1)
            if not enabled:
                mark.configure(text=number, foreground=theme.SIDEBAR_FAINT)
                name.configure(foreground=theme.SIDEBAR_FAINT,
                               font=(self.fonts["ui"], theme.SIZE_BODY))
                continue
            if state == "done" or (state == "run" and index < position):
                mark.configure(text="✓", foreground=theme.SIDEBAR_GLOW)
                name.configure(foreground=theme.SIDEBAR_MUTED,
                               font=(self.fonts["ui"], theme.SIZE_BODY))
            elif state == "run" and index == position:
                mark.configure(text=number, foreground=theme.SIDEBAR_GLOW)
                name.configure(foreground="#FFFFFF",
                               font=(self.fonts["ui"], theme.SIZE_BODY, "bold"))
            else:
                mark.configure(text=number, foreground=theme.SIDEBAR_MUTED)
                name.configure(foreground=theme.SIDEBAR_TEXT,
                               font=(self.fonts["ui"], theme.SIZE_BODY))


# ===== vòng tiến độ =========================================================

class Ring(tk.Canvas):
    """Vòng tiến độ: con số chủ đạo ở giữa, một dòng chú thích bên dưới."""

    def __init__(self, master, size: int, thickness: int, fonts: dict,
                 hero_px: int = theme.HERO_PX) -> None:
        super().__init__(master, width=size, height=size, background=theme.PANEL,
                         highlightthickness=0, borderwidth=0)
        self.size, self.thickness = size, thickness
        centre = size // 2
        self._image = self.create_image(centre, centre)
        self._hero = self.create_text(centre, centre - hero_px // 5, text="", fill=theme.INK,
                                      font=(fonts["display"], -hero_px))
        # Chú thích tự xuống dòng cho vừa lòng vòng.
        self._caption = self.create_text(centre, centre + hero_px // 2 + 4, text="",
                                         fill=theme.FAINT, anchor="n", justify="center",
                                         width=size - 2 * thickness - 16,
                                         font=(fonts["ui"], theme.SIZE_HINT - 1))
        self.show(0.0, "", "")

    def show(self, fraction: float, hero: str, caption: str) -> None:
        image = rounded.ring_image(self.size, self.thickness, fraction,
                                   theme.ACCENT_TRACK, theme.ACCENT, theme.PANEL)
        self.itemconfigure(self._image, image=image)
        self.itemconfigure(self._hero, text=hero)
        self.itemconfigure(self._caption, text=caption)


# ===== cửa sổ chính =========================================================


def _open_path(path: Path, select: bool = False) -> None:
    """Mở file bằng chương trình mặc định, hoặc mở thư mục (chọn sẵn file)."""
    if sys.platform == "win32":
        if select:
            subprocess.Popen(["explorer", "/select,", str(path)])
        else:
            os.startfile(str(path))       # noqa: S606 - mở file của chính người dùng
    else:  # pragma: no cover - app chạy trên Windows
        target = path.parent if select else path
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(target)])

class App(ttk.Frame):
    def __init__(self, master: tk.Tk) -> None:
        # Áp theme trước khi dựng bất kỳ widget nào: ttk gán kiểu lúc tạo widget.
        self.fonts = theme.apply(master)
        super().__init__(master)
        self.master = master
        self.settings = Settings.load()
        self.mode = self.settings.mode if self.settings.mode in COLUMNS else "srt"
        self.page = self.mode
        self.run_mode = self.mode

        self.events: queue.Queue[pipeline.Event] = queue.Queue()
        self.scan_results: queue.Queue[tuple[int, list[Entry] | Exception]] = queue.Queue()
        self.model_results: queue.Queue[tuple[list[str], str] | Exception] = queue.Queue()
        self.local_results: queue.Queue[list[str] | Exception] = queue.Queue()
        self.cancel = threading.Event()
        self.worker: threading.Thread | None = None
        # Mỗi lần quét mang một số thứ tự; kết quả của lần quét cũ bị bỏ qua.
        self.scan_generation = 0

        # Trạng thái bảng. Khoá là đường dẫn tuyệt đối dạng chuỗi.
        self.entries: list[Entry] = []
        self.by_path: dict[str, Entry] = {}
        self.order: list[str] = []      # thứ tự hiển thị, cũng là thứ tự làm và nối video
        self.unpicked: set[str] = set()  # video bị bỏ tích: không làm, không gộp
        self.cells: dict[str, dict[str, tuple[str, str]]] = {}
        self.finished: dict[str, dict[str, bool]] = {"srt": {}, "docx": {}}
        self._dragging: str | None = None
        # File vừa kéo thả, chờ quét xong thì tích: (khoá, chỉ làm những file này?).
        self.pending_drop: tuple[list[str], bool] | None = None
        self.empty_summary = "Chưa chọn thư mục"

        self.run_started: float | None = None
        self.started_at = datetime.now()
        self.timer_job: str | None = None
        self.meter_mode = "folder"
        self.step_current: str | None = None

        self._keys: list[str] = []
        self.keys_hidden = True

        self._build()
        self._setup_drop()
        self._apply_settings()
        self.pack(fill="both", expand=True)
        self._show_page(self.page)
        self.after(POLL_INTERVAL_MS, self._drain)

        if self.var_dir.get():
            self._start_scan()

    # ----- dựng giao diện -------------------------------------------------

    def _build(self) -> None:
        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)

        self.sidebar = Sidebar(self, self.fonts, self._navigate)
        self.sidebar.grid(row=0, column=0, sticky="ns")

        main = ttk.Frame(self, padding=(22, 18, 12, 16))
        main.grid(row=0, column=1, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(2, weight=1)
        self.main = main

        head = ttk.Frame(main)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)
        self.var_title = tk.StringVar()
        ttk.Label(head, textvariable=self.var_title, style="PageTitle.TLabel").grid(
            row=0, column=0, sticky="w")
        self.var_lead = tk.StringVar()
        lead = ttk.Label(head, textvariable=self.var_lead, style="PageLead.TLabel",
                         justify="left")
        lead.grid(row=1, column=0, sticky="ew", pady=(2, 0))
        self._wrap(lead)

        self._build_folder(main)

        self.split = ttk.PanedWindow(main, orient="vertical")
        self.split.grid(row=2, column=0, sticky="nsew", pady=(14, 0))
        self.page_host = ttk.Frame(self.split)
        self.page_host.columnconfigure(0, weight=1)
        self.page_host.rowconfigure(0, weight=1)
        self._build_log(self.split)
        self.split.add(self.page_host, weight=5)
        self.split.add(self.log_frame, weight=1)

        self.mode_view = ttk.Frame(self.page_host)
        self.mode_view.columnconfigure(0, weight=1)
        self.mode_view.rowconfigure(1, weight=1)
        self._build_mode_options(self.mode_view)
        self._build_list(self.mode_view)

        self.asr_page = self._build_asr_page(self.page_host)
        self.gemini_page = self._build_gemini_page(self.page_host)

        right = ttk.Frame(self, padding=(4, 18, 18, 16), width=PROGRESS_WIDTH)
        right.grid(row=0, column=2, sticky="ns")
        # Giữ bề rộng cố định, kẻo tên file dài đẩy cả cột giữa co giật theo.
        right.grid_propagate(False)
        right.rowconfigure(0, weight=1)
        right.columnconfigure(0, weight=1, minsize=PROGRESS_WIDTH - 22)
        self._build_progress_card(right)

    def _build_folder(self, parent) -> None:
        frame = ttk.Frame(parent)
        frame.grid(row=1, column=0, sticky="ew", pady=(14, 0))
        frame.columnconfigure(1, weight=1)
        self.folder_bar = frame

        ttk.Label(frame, text="Thư mục", style="Muted.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 10))
        self.var_dir = tk.StringVar()
        ttk.Entry(frame, textvariable=self.var_dir, style="Rounded.TEntry",
                  font=(self.fonts["ui"], theme.SIZE_BODY)).grid(row=0, column=1, sticky="ew")
        ttk.Button(frame, text="Chọn…", command=self._pick_dir,
                   style="Rounded.TButton").grid(row=0, column=2, padx=(8, 0))
        ttk.Button(frame, text="Quét lại", command=self._start_scan,
                   style="Rounded.TButton").grid(row=0, column=3, padx=(6, 0))

        row = ttk.Frame(frame)
        row.grid(row=1, column=1, columnspan=3, sticky="w", pady=(6, 0))
        self.var_recursive = tk.BooleanVar(value=True)
        ttk.Checkbutton(row, text="Cả thư mục con", variable=self.var_recursive,
                        command=self._start_scan, style="Rounded.TCheckbutton").grid(
            row=0, column=0, sticky="w")
        self.var_overwrite = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Làm lại cả video đã xong",
                        variable=self.var_overwrite, style="Rounded.TCheckbutton").grid(
            row=0, column=1, sticky="w", padx=(18, 0))

    def _card(self, parent, padding=(16, 12, 16, 14)) -> ttk.Frame:
        return ttk.Frame(parent, style="Card.TFrame", padding=padding)

    def _build_mode_options(self, parent) -> None:
        """Thẻ tuỳ chọn ngắn phía trên bảng, mỗi chế độ một bộ."""
        host = ttk.Frame(parent)
        host.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        host.columnconfigure(0, weight=1)

        languages = [label for label, _ in LANGUAGES]

        # --- Phụ đề ---
        card = self._card(host)
        card.columnconfigure(2, weight=1)
        self.opts_srt = card
        ttk.Label(card, text="Ngôn ngữ nói", style="CardMuted.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 10))
        self.var_language = tk.StringVar()
        combo = ttk.Combobox(card, textvariable=self.var_language, values=languages,
                             state="readonly", width=30, style="Card.TCombobox")
        combo.grid(row=0, column=1, sticky="w")
        combo.bind("<<ComboboxSelected>>", lambda _e: self._on_language_change("srt"))
        ttk.Label(card, text="Lấy chữ từ", style="CardMuted.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 10), pady=(8, 0))
        source_row = ttk.Frame(card, style="OnCard.TFrame")
        source_row.grid(row=1, column=1, columnspan=3, sticky="w", pady=(8, 0))
        self.var_source = tk.StringVar(value=SOURCES[0][0])
        combo = ttk.Combobox(source_row, textvariable=self.var_source,
                             values=[label for label, _ in SOURCES], state="readonly",
                             width=30, style="Card.TCombobox")
        combo.grid(row=0, column=0, sticky="w")
        combo.bind("<<ComboboxSelected>>", lambda _e: self._apply_source())
        self.btn_region = ttk.Button(source_row, text="Chọn vùng phụ đề...",
                                     command=self._pick_region, style="CardRounded.TButton")
        self.btn_region.grid(row=0, column=1, sticky="w", padx=(12, 0))
        self.var_region = tk.StringVar()
        ttk.Label(source_row, textvariable=self.var_region, style="CardMuted.TLabel").grid(
            row=0, column=2, sticky="w", padx=(10, 0))
        self.ocr_region = ocr_mod.Region()
        checks = ttk.Frame(card, style="OnCard.TFrame")
        checks.grid(row=2, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.var_translate = tk.BooleanVar(value=False)
        ttk.Checkbutton(checks, text="Dịch sang tiếng Việt", variable=self.var_translate,
                        style="OnCard.TCheckbutton").grid(row=0, column=0, sticky="w")
        self.var_keep_stt = tk.BooleanVar(value=False)
        ttk.Checkbutton(checks, text="Giữ bản nguyên ngữ .stt", variable=self.var_keep_stt,
                        style="OnCard.TCheckbutton").grid(row=0, column=1, sticky="w",
                                                          padx=(14, 0))
        self.btn_translate = ttk.Button(card, text="Dịch các .stt đã có",
                                        command=self._translate_existing,
                                        style="CardRounded.TButton")
        self.btn_translate.grid(row=0, column=3, sticky="ew", padx=(12, 0))
        self.btn_label = ttk.Button(card, text="Chỉ nhận người nói",
                                    command=self._label_speakers,
                                    style="CardRounded.TButton")
        self.btn_label.grid(row=2, column=3, sticky="ew", padx=(12, 0), pady=(8, 0))
        self.lbl_advice_srt = ttk.Label(card, style="CardHint.TLabel", justify="left")
        self.lbl_advice_srt.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        self._wrap(self.lbl_advice_srt)

        # --- Văn bản ---
        card = self._card(host)
        card.columnconfigure(2, weight=1)
        self.opts_docx = card
        ttk.Label(card, text="Ngôn ngữ nói", style="CardMuted.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 10))
        self.var_doc_language = tk.StringVar()
        combo = ttk.Combobox(card, textvariable=self.var_doc_language, values=languages,
                             state="readonly", width=30, style="Card.TCombobox")
        combo.grid(row=0, column=1, sticky="w")
        combo.bind("<<ComboboxSelected>>", lambda _e: self._on_language_change("docx"))
        checks = ttk.Frame(card, style="OnCard.TFrame")
        checks.grid(row=1, column=0, columnspan=4, sticky="w", pady=(8, 0))
        self.var_doc_magazine = tk.BooleanVar(value=True)
        ttk.Checkbutton(checks, text="Dàn trang kiểu tạp chí (AI chia mục, chọn câu trích)",
                        variable=self.var_doc_magazine,
                        style="OnCard.TCheckbutton").grid(row=0, column=0, sticky="w")
        self.var_doc_summary = tk.BooleanVar(value=True)
        ttk.Checkbutton(checks, text="Thêm trang tóm tắt ý chính", variable=self.var_doc_summary,
                        style="OnCard.TCheckbutton").grid(row=0, column=1, sticky="w",
                                                          padx=(18, 0))
        self.btn_reedit = ttk.Button(card, text="Biên tập lại từ .txt",
                                     command=self._reedit_documents,
                                     style="CardRounded.TButton")
        self.btn_reedit.grid(row=0, column=3, sticky="e", padx=(12, 0))
        self.lbl_advice_docx = ttk.Label(card, style="CardHint.TLabel", justify="left")
        self.lbl_advice_docx.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(4, 0))
        self._wrap(self.lbl_advice_docx)

    def _build_list(self, parent) -> None:
        frame = self._card(parent, padding=(14, 10, 12, 12))
        frame.grid(row=1, column=0, sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        head = ttk.Frame(frame, style="OnCard.TFrame")
        head.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        head.columnconfigure(0, weight=1)
        self.var_summary = tk.StringVar(value="Chưa chọn thư mục")
        ttk.Label(head, textvariable=self.var_summary, style="CardTitle.TLabel").grid(
            row=0, column=0, sticky="w")
        self.var_only_todo = tk.BooleanVar(value=False)
        ttk.Checkbutton(head, text="Chỉ hiện video chưa xong", style="OnCard.TCheckbutton",
                        variable=self.var_only_todo,
                        command=self._render_tree).grid(row=0, column=1, sticky="e")

        box = ttk.Frame(frame, style="OnCard.TFrame")
        box.grid(row=1, column=0, columnspan=2, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)

        self.tree = ttk.Treeview(box, columns=("no", "name", "size", "a", "b"),
                                 show="tree headings", height=6, style="Cue.Treeview",
                                 selectmode="browse")
        # Cột đầu: ô tích chọn video cần làm, cạnh đó là chấm trạng thái. Màu nằm
        # ở chấm, chữ luôn giữ màu mực. Treeview chỉ cho ảnh ở cột đầu nên ghép một.
        self.tree.column("#0", width=PICK_WIDTH, minwidth=PICK_WIDTH, stretch=False,
                         anchor="w")
        self.dots = {(picked, name): rounded.pick_image(picked, colour, on_fill=theme.ACCENT)
                     for name, colour in theme.STATUS_DOTS.items()
                     for picked in (True, False)}
        self.heading_marks = {picked: rounded.pick_image(picked, theme.PANEL,
                                                         on_fill=theme.ACCENT)
                              for picked in (True, False)}
        # Bấm tiêu đề cột đầu: chọn hết, hoặc bỏ hết nếu đang chọn hết.
        self.tree.heading("#0", text="", image=self.heading_marks[True], anchor="w",
                          command=self._toggle_all)
        for key, title, width, anchor, stretch in (
            ("no", "#", 34, "e", False),
            ("name", "Tên file", 200, "w", True),
            ("size", "Dung lượng", 88, "e", False),
            ("a", "", 118, "w", False),
            ("b", "", 118, "w", False),
        ):
            self.tree.heading(key, text=title, anchor=anchor)
            self.tree.column(key, width=width, minwidth=width if not stretch else 110,
                             anchor=anchor, stretch=stretch)
        self.tree.grid(row=0, column=0, sticky="nsew")
        self._scrollbar(box, self.tree).grid(row=0, column=1, sticky="ns")
        # Treeview không tự co cột giãn được khi cửa sổ hẹp lại, nên tự tính:
        # cột tên file nhận phần còn lại sau các cột cố định.
        fixed = PICK_WIDTH + 34 + 88 + 118 + 118
        self.tree.bind("<Configure>", lambda e: self.tree.column(
            "name", width=max(e.width - fixed - 4, 110)))

        self.tree.tag_configure("odd", background=theme.ZEBRA)
        for name, tint in theme.ROW_TINTS.items():
            self.tree.tag_configure(name, background=tint)

        self.empty = ttk.Frame(box, style="OnCard.TFrame")
        self.var_empty_title = tk.StringVar(value="Chưa có video nào")
        ttk.Label(self.empty, textvariable=self.var_empty_title,
                  style="EmptyTitle.TLabel").pack()
        self.var_empty = tk.StringVar(value="Chọn thư mục chứa video để bắt đầu.")
        ttk.Label(self.empty, textvariable=self.var_empty,
                  style="EmptyHint.TLabel").pack(pady=(4, 12))
        ttk.Button(self.empty, text="Chọn thư mục…", style="CardRounded.TButton",
                   command=self._pick_dir).pack()

        self.tree.bind("<ButtonPress-1>", self._drag_start)
        self.tree.bind("<B1-Motion>", self._drag_move)
        self.tree.bind("<ButtonRelease-1>", self._drag_end)
        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self._preview_selected(), add="+")

        tools = ttk.Frame(frame, style="OnCard.TFrame")
        tools.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        tools.columnconfigure(0, weight=1)
        self.var_hint = tk.StringVar()
        hint = ttk.Label(tools, style="CardHint.TLabel", textvariable=self.var_hint)
        hint.grid(row=0, column=0, sticky="w")
        for column, (text, command) in enumerate((
            ("Mở file", self._open_output),
            ("Mở thư mục", self._open_folder),
            ("↑ Lên", lambda: self._nudge(-1)),
            ("↓ Xuống", lambda: self._nudge(1)),
            ("Sắp lại theo tên", self._reset_order),
        ), start=1):
            ttk.Button(tools, text=text, style="Quiet.TButton",
                       command=command).grid(row=0, column=column)
        self.btn_merge = ttk.Button(tools, text="Gộp video…", style="Quiet.TButton",
                                    command=self._merge_videos)
        self.btn_merge.grid(row=0, column=6)

    def _build_log(self, parent) -> None:
        frame = self._card(parent, padding=(14, 8, 12, 12))
        frame.rowconfigure(1, weight=1)
        frame.columnconfigure(0, weight=1)
        self.log_frame = frame

        head = ttk.Frame(frame, style="OnCard.TFrame")
        head.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        head.columnconfigure(0, weight=1)
        ttk.Label(head, text="Nhật ký", style="CardMuted.TLabel").grid(
            row=0, column=0, sticky="w")
        ttk.Button(head, text="Xoá", style="Quiet.TButton",
                   command=self._clear_log).grid(row=0, column=1, sticky="e")

        self.log = self._text(frame, height=4, mono=True, readonly=True, on_card=True)
        self.log.grid(row=1, column=0, sticky="nsew")
        self._scrollbar(frame, self.log).grid(row=1, column=1, sticky="ns")
        for level, color in theme.LOG_COLORS.items():
            self.log.tag_configure(level, foreground=color)

    def _build_asr_page(self, parent) -> ttk.Frame:
        page = ttk.Frame(parent)
        page.columnconfigure(0, weight=1)
        card = self._card(page, padding=(18, 14, 18, 16))
        card.grid(row=0, column=0, sticky="ew")
        for col in (1, 3):
            card.columnconfigure(col, weight=1)

        ttk.Label(card, text="Model Whisper", style="CardTitle.TLabel").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))
        self.var_model = tk.StringVar()
        self._combo(card, 1, 0, "Model", self.var_model, MODELS, self._on_model_change)
        self.var_compute = tk.StringVar()
        self._combo(card, 1, 2, "Compute type", self.var_compute, COMPUTE_TYPES)
        self.var_variant = tk.StringVar()
        self._combo(card, 2, 0, "Chữ Trung", self.var_variant,
                    [label for label, _ in CHINESE_VARIANTS])

        tools = ttk.Frame(card, style="OnCard.TFrame")
        tools.grid(row=3, column=0, columnspan=4, sticky="w", pady=(8, 0))
        ttk.Label(tools, text="Batch size", style="CardMuted.TLabel").grid(row=0, column=0)
        self.var_batch = tk.IntVar(value=8)
        ttk.Spinbox(tools, from_=1, to=32, textvariable=self.var_batch, width=5).grid(
            row=0, column=1, padx=(8, 22))
        self.var_vad = tk.BooleanVar(value=True)
        ttk.Checkbutton(tools, text="Lọc khoảng lặng", variable=self.var_vad,
                        style="OnCard.TCheckbutton").grid(row=0, column=2, padx=(0, 18))
        self.var_gap_fill = tk.BooleanVar(value=True)
        ttk.Checkbutton(tools, text="Nghe lại đoạn bị lọc", variable=self.var_gap_fill,
                        style="OnCard.TCheckbutton").grid(row=0, column=3, padx=(0, 18))
        self.var_filter = tk.BooleanVar(value=True)
        ttk.Checkbutton(tools, text="Lọc câu rác", variable=self.var_filter,
                        style="OnCard.TCheckbutton").grid(row=0, column=4)
        self.var_ai_after = tk.BooleanVar(value=False)
        ttk.Checkbutton(tools, text="Nhận dạng hết rồi mới dịch", variable=self.var_ai_after,
                        style="OnCard.TCheckbutton").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(8, 0), padx=(0, 22))
        self.var_separate = tk.BooleanVar(value=False)
        ttk.Checkbutton(tools, text="Tách giọng khỏi nhạc nền", variable=self.var_separate,
                        style="OnCard.TCheckbutton").grid(
            row=1, column=2, columnspan=2, sticky="w", pady=(8, 0))
        if not separator_mod.available():
            ttk.Label(tools, text="chưa cài, chạy setup_gpu.bat",
                      style="CardMuted.TLabel").grid(
                row=1, column=4, sticky="w", pady=(8, 0))
        self.speakers_installed = speakers_mod.available()
        self.var_speakers = tk.BooleanVar(value=True)
        ttk.Checkbutton(tools, text="Nhận người nói (giọng nam/nữ)", variable=self.var_speakers,
                        style="OnCard.TCheckbutton").grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(8, 0), padx=(0, 22))
        self.var_speaker_file = tk.BooleanVar(value=True)
        self.chk_speaker_file = ttk.Checkbutton(
            tools, text="Lưu cho trình phát (.speakers.json)", variable=self.var_speaker_file,
            style="OnCard.TCheckbutton")
        self.chk_speaker_file.grid(row=2, column=2, columnspan=2, sticky="w", pady=(8, 0))
        if not self.speakers_installed:
            ttk.Label(tools, text="chưa cài, chạy setup_gpu.bat",
                      style="CardMuted.TLabel").grid(
                row=2, column=4, sticky="w", pady=(8, 0))
        self.var_speakers.trace_add("write", lambda *_: self._sync_speaker_file())
        self._sync_speaker_file()

        hint = ttk.Label(card, style="CardHint.TLabel", justify="left", text=(
            "large-v3 chính xác nhất cho tiếng Trung và tiếng Việt. Báo hết VRAM thì đổi "
            "Compute type sang int8_float16 hoặc giảm Batch size. Whisper luôn nghe trọn "
            "âm thanh: Lọc khoảng lặng chọn chỗ cắt và chỉ ra chỗ có lời để nghe lại nếu "
            "Whisper bỏ sót; Nghe lại đoạn bị lọc cho Whisper nghe cả đoạn chỉ có nhạc. Nên "
            "bật cả hai. Lọc câu rác bỏ những câu Whisper hay bịa ở đoạn "
            "nhạc nền, như lời kêu gọi đăng ký kênh. Tách giọng khỏi nhạc nền cho Whisper "
            "nghe bản chỉ còn giọng người: cần card NVIDIA, thêm chừng 1 phút cho mỗi 5 phút "
            "video, và không phải video nào cũng nghe tốt hơn nên mặc định tắt. Nhận dạng "
            "hết rồi mới dịch: nghe xong cả loạt, trả Whisper khỏi card rồi mới dịch hay "
            "biên tập, để LLM trên máy có thêm VRAM; nên bật khi card dưới 16 GB. "
            "Nhận người nói nghe xem ai đang nói và giọng nam hay nữ, để AI dịch xưng hô "
            "đúng; thêm chừng 1–2 phút cho mỗi giờ video. Lưu cho trình phát ghi file "
            ".speakers.json cạnh phụ đề để trình phát như MC3D Player đọc bằng giọng "
            "nam/nữ."))
        hint.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(10, 0))
        self._wrap(hint)

        ttk.Separator(card).grid(row=5, column=0, columnspan=4, sticky="ew", pady=14)
        ttk.Label(card, text="Thư mục model", style="CardMuted.TLabel").grid(
            row=6, column=0, sticky="w", padx=(0, 12))
        row = ttk.Frame(card, style="OnCard.TFrame")
        row.grid(row=6, column=1, columnspan=3, sticky="ew")
        row.columnconfigure(0, weight=1)
        self.var_model_dir = tk.StringVar()
        ttk.Entry(row, textvariable=self.var_model_dir, style="Card.TEntry",
                  font=(self.fonts["ui"], theme.SIZE_HINT)).grid(row=0, column=0, sticky="ew")
        ttk.Button(row, text="Chọn…", command=self._pick_model_dir,
                   style="CardRounded.TButton").grid(row=0, column=1, padx=(8, 0))
        ttk.Button(row, text="Mặc định", command=self._reset_model_dir,
                   style="CardRounded.TButton").grid(row=0, column=2, padx=(6, 0))
        hint = ttk.Label(card, style="CardHint.TLabel", justify="left", text=(
            "Để trống là dùng models\\ cạnh app. Trỏ vào cache HuggingFace nếu muốn "
            "dùng lại model đã tải cho phần mềm khác."))
        hint.grid(row=7, column=1, columnspan=3, sticky="ew", pady=(5, 0))
        self._wrap(hint)
        return page

    def _build_gemini_page(self, parent) -> ttk.Frame:
        page = ttk.Frame(parent)
        page.columnconfigure(0, weight=1, uniform="half")
        page.columnconfigure(1, weight=1, uniform="half")
        page.rowconfigure(1, weight=1)

        # --- nguồn AI: Gemini hoặc LLM trên máy ---
        card = self._card(page, padding=(18, 14, 18, 16))
        card.grid(row=0, column=0, columnspan=2, sticky="ew")
        card.columnconfigure(0, weight=1)
        head = ttk.Frame(card, style="OnCard.TFrame")
        head.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        ttk.Label(head, text="Nguồn AI", style="CardTitle.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 18))
        self.var_provider = tk.StringVar(value="gemini")
        for column, (value, label) in enumerate((
                ("gemini", "Gemini (Google)"),
                ("local", "Trên máy: LM Studio, Ollama")), start=1):
            ttk.Radiobutton(head, text=label, value=value, variable=self.var_provider,
                            style="OnCard.TRadiobutton",
                            command=self._apply_provider).grid(
                row=0, column=column, sticky="w", padx=(0, 16))

        self.gemini_box = self._build_gemini_box(card)
        self.local_box = self._build_local_box(card)
        self._apply_provider()

        # --- dịch phụ đề ---
        card = self._card(page, padding=(18, 14, 18, 16))
        card.grid(row=1, column=0, sticky="nsew", pady=(12, 0), padx=(0, 6))
        card.columnconfigure(0, weight=1)
        card.rowconfigure(2, weight=1)
        head = ttk.Frame(card, style="OnCard.TFrame")
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)
        ttk.Label(head, text="Dịch phụ đề", style="CardTitle.TLabel").grid(
            row=0, column=0, sticky="w")
        self.var_preset = tk.StringVar(value=PROMPT_PRESETS[0][0])
        preset = ttk.Combobox(head, textvariable=self.var_preset, width=31, state="readonly",
                              values=[label for label, _ in PROMPT_PRESETS],
                              style="Card.TCombobox")
        preset.grid(row=0, column=1, sticky="e")
        preset.bind("<<ComboboxSelected>>", self._apply_preset)
        hint = ttk.Label(card, style="CardHint.TLabel", justify="left", text=(
            "Dặn cách xưng hô và văn phong. Tiếng Trung không phân biệt vai vế nên máy "
            "dịch phải tự đoán; chọn một mẫu rồi sửa cho hợp phim."))
        hint.grid(row=1, column=0, sticky="ew", pady=(6, 6))
        self._wrap(hint)
        self.prompt_box = self._text(card, height=4)
        self.prompt_box.grid(row=2, column=0, sticky="nsew")
        size = ttk.Frame(card, style="OnCard.TFrame")
        size.grid(row=3, column=0, sticky="w", pady=(10, 0))
        ttk.Label(size, text="Mỗi lần gửi", style="CardMuted.TLabel").grid(row=0, column=0)
        self.var_translate_batch = tk.IntVar(value=200)
        ttk.Spinbox(size, from_=20, to=500, increment=20, width=6,
                    textvariable=self.var_translate_batch).grid(row=0, column=1, padx=(8, 6))
        ttk.Label(size, text="dòng", style="CardMuted.TLabel").grid(row=0, column=2)

        # --- biên tập văn bản ---
        card = self._card(page, padding=(18, 14, 18, 16))
        card.grid(row=1, column=1, sticky="nsew", pady=(12, 0), padx=(6, 0))
        card.columnconfigure(0, weight=1)
        card.rowconfigure(2, weight=1)
        ttk.Label(card, text="Biên tập văn bản", style="CardTitle.TLabel").grid(
            row=0, column=0, sticky="w")
        hint = ttk.Label(card, style="CardHint.TLabel", justify="left", text=(
            "Ghi tên riêng, thuật ngữ hay bị nghe sai, mỗi dòng một mục. AI chỉ sửa chính "
            "tả, dấu câu và chia đoạn; phần nào thêm hoặc bớt quá nhiều chữ so với bản gốc "
            "sẽ giữ nguyên bản chép lời."))
        hint.grid(row=1, column=0, sticky="ew", pady=(6, 6))
        self._wrap(hint)
        self.notes_box = self._text(card, height=4)
        self.notes_box.grid(row=2, column=0, sticky="nsew")
        return page

    def _build_gemini_box(self, card) -> ttk.Frame:
        box = ttk.Frame(card, style="OnCard.TFrame")
        box.columnconfigure(1, weight=1)
        keys = ttk.Frame(box, style="OnCard.TFrame")
        keys.grid(row=0, column=0, columnspan=3, sticky="ew")
        keys.columnconfigure(0, weight=1)
        self.keys_box = self._text(keys, height=3, mono=True)
        self.keys_box.grid(row=0, column=0, sticky="ew")
        self._scrollbar(keys, self.keys_box).grid(row=0, column=1, sticky="ns")
        self.btn_eye = ttk.Button(keys, text="Hiện key", width=10, style="CardRounded.TButton",
                                  command=self._toggle_key_visibility)
        self.btn_eye.grid(row=0, column=2, sticky="n", padx=(8, 0))
        hint = ttk.Label(box, style="CardHint.TLabel", justify="left", text=(
            "API key, mỗi dòng một key, tạo miễn phí tại aistudio.google.com/apikey. Hết "
            "hạn mức thì tự chuyển key kế tiếp. Google tính hạn mức theo project, nên nhiều "
            "key cùng project vẫn chung quota."))
        hint.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(5, 12))
        self._wrap(hint)

        ttk.Label(box, text="Model", style="CardMuted.TLabel").grid(row=2, column=0, sticky="w")
        bottom = ttk.Frame(box, style="OnCard.TFrame")
        bottom.grid(row=2, column=1, columnspan=2, sticky="ew", padx=(10, 0))
        self.var_gemini_model = tk.StringVar(value=DEFAULT_GEMINI_MODEL)
        self.combo_gemini = ttk.Combobox(bottom, textvariable=self.var_gemini_model,
                                         values=SUGGESTED_MODELS, width=28,
                                         style="Card.TCombobox")
        self.combo_gemini.grid(row=0, column=0)
        self.btn_models = ttk.Button(bottom, text="Lấy danh sách", style="CardRounded.TButton",
                                     command=self._refresh_models)
        self.btn_models.grid(row=0, column=1, padx=(8, 6))
        self.btn_check_keys = ttk.Button(bottom, text="Kiểm tra key",
                                         style="CardRounded.TButton", command=self._check_keys)
        self.btn_check_keys.grid(row=0, column=2)
        return box

    def _build_local_box(self, card) -> ttk.Frame:
        box = ttk.Frame(card, style="OnCard.TFrame")
        box.columnconfigure(3, weight=1)       # nút nằm sát ô nhập
        ttk.Label(box, text="Địa chỉ", style="CardMuted.TLabel").grid(row=0, column=0, sticky="w")
        self.var_local_url = tk.StringVar(value=LOCAL_URL)
        ttk.Entry(box, textvariable=self.var_local_url, width=34, style="Card.TEntry").grid(
            row=0, column=1, sticky="w", padx=(10, 8))
        self.btn_check_local = ttk.Button(box, text="Kiểm tra kết nối",
                                          style="CardRounded.TButton",
                                          command=self._check_local)
        self.btn_check_local.grid(row=0, column=2, sticky="w")

        ttk.Label(box, text="Model", style="CardMuted.TLabel").grid(
            row=1, column=0, sticky="w", pady=(10, 0))
        self.var_local_model = tk.StringVar(value="")
        self.combo_local = ttk.Combobox(box, textvariable=self.var_local_model, width=34,
                                        style="Card.TCombobox")
        self.combo_local.grid(row=1, column=1, sticky="w", padx=(10, 8), pady=(10, 0))
        self.btn_local_models = ttk.Button(box, text="Lấy danh sách",
                                           style="CardRounded.TButton",
                                           command=self._refresh_local_models)
        self.btn_local_models.grid(row=1, column=2, sticky="ew", pady=(10, 0))

        hint = ttk.Label(box, style="CardHint.TLabel", justify="left", text=(
            "Mở LM Studio, vào Developer và bật Start Server; Ollama thì dùng địa chỉ "
            "http://localhost:11434/v1. Để trống ô model thì dùng model đang nạp. Không cần "
            "API key, chữ không rời khỏi máy, nhưng chậm hơn Gemini và model nhỏ biên tập "
            "tiếng Việt kém hơn: phần nào AI sửa quá tay vẫn giữ nguyên bản chép lời."))
        hint.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(10, 0))
        self._wrap(hint)
        return box

    def _apply_provider(self) -> None:
        local = self.var_provider.get() == "local"
        (self.gemini_box if local else self.local_box).grid_remove()
        (self.local_box if local else self.gemini_box).grid(row=1, column=0, sticky="ew")
        self._refresh_advice()

    def _uses_local(self) -> bool:
        return self.var_provider.get() == "local"

    def _build_progress_card(self, parent) -> None:
        """Thẻ Tiến độ - thứ người dùng nhìn suốt hàng giờ khi để app chạy."""
        card = self._card(parent, padding=(18, 14, 18, 18))
        card.grid(row=0, column=0, sticky="nsew")
        card.columnconfigure(0, weight=1, uniform="tile")
        card.columnconfigure(1, weight=1, uniform="tile")

        ttk.Label(card, text="Tiến độ", style="CardTitle.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w")
        # Vòng nhỏ, bốn ô thời gian xếp bên cạnh: nhường chỗ cho video ở khung Xem trước.
        top = ttk.Frame(card, style="OnCard.TFrame")
        top.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 6))
        self.ring = Ring(top, size=124, thickness=10, fonts=self.fonts, hero_px=30)
        self.ring.grid(row=0, column=0, sticky="nw")
        stack = ttk.Frame(top, style="OnCard.TFrame")
        stack.grid(row=0, column=1, sticky="nw", padx=(16, 0))
        self.tiles: dict[str, tk.StringVar] = {}
        for index, (key, label) in enumerate((
            ("elapsed", "Đã chạy"), ("remaining", "Còn lại"),
            ("started", "Bắt đầu lúc"), ("finish", "Xong lúc"),
        )):
            ttk.Label(stack, text=label, style="TileLabel.TLabel").grid(
                row=index * 2, column=0, sticky="w")
            self.tiles[key] = tk.StringVar(value="—")
            ttk.Label(stack, textvariable=self.tiles[key], style="TileValue.TLabel").grid(
                row=index * 2 + 1, column=0, sticky="w", pady=(0, 3))

        self.var_file = tk.StringVar(value="")
        ttk.Label(card, textvariable=self.var_file, style="FileName.TLabel",
                  anchor="w").grid(row=2, column=0, columnspan=2, sticky="ew")
        self.var_status = tk.StringVar(value="Sẵn sàng")
        ttk.Label(card, textvariable=self.var_status, style="Stage.TLabel", anchor="w",
                  justify="left", wraplength=PROGRESS_WIDTH - 60).grid(
            row=3, column=0, columnspan=2, sticky="ew", pady=(2, 0))

        self.bar_file = ttk.Progressbar(card, maximum=100,
                                        style="CardPill.Horizontal.TProgressbar")
        self.bar_file.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(8, 12))

        ttk.Separator(card).grid(row=5, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        self.preview = Preview(card, self.fonts)
        self.preview.grid(row=6, column=0, columnspan=2, sticky="nsew")
        card.rowconfigure(6, weight=1)
        self.btn_start = ttk.Button(card, text=START_LABEL[self.mode],
                                    style="CardAccent.TButton", command=self._start)
        self.btn_start.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        self.btn_stop = ttk.Button(card, text="Dừng", style="CardRounded.TButton",
                                   command=self._stop, state="disabled")
        self.btn_stop.grid(row=8, column=0, columnspan=2, sticky="ew", pady=(8, 0))

    # ----- widget dùng lại ------------------------------------------------

    def _combo(self, parent, row, col, label, variable, values, callback=None) -> None:
        ttk.Label(parent, text=label, style="CardMuted.TLabel").grid(
            row=row, column=col, sticky="w", pady=5, padx=(0, 10))
        combo = ttk.Combobox(parent, textvariable=variable, values=values,
                             state="readonly", width=22, style="Card.TCombobox")
        combo.grid(row=row, column=col + 1, sticky="ew", pady=5, padx=(0, 20))
        if callback is not None:
            combo.bind("<<ComboboxSelected>>", callback)

    def _text(self, parent, height: int, mono: bool = False,
              readonly: bool = False, on_card: bool = False) -> tk.Text:
        # relief="solid" của Tk luôn vẽ viền đen, nên viền mảnh có màu phải đi
        # qua highlight. Nhật ký nằm sẵn trên thẻ trắng thì bỏ viền luôn.
        widget = tk.Text(
            parent, height=height, wrap="word", relief="flat", borderwidth=0,
            background=theme.PANEL, foreground=theme.INK,
            highlightthickness=0 if on_card else 1,
            highlightbackground=theme.LINE, highlightcolor=theme.ACCENT,
            padx=10, pady=8, undo=not readonly,
            insertbackground=theme.INK, selectbackground=theme.SELECT,
            font=(self.fonts["mono"] if mono else self.fonts["ui"],
                  theme.SIZE_HINT if mono else theme.SIZE_BODY),
        )
        widget.configure(state="disabled" if readonly else "normal")
        return widget

    @staticmethod
    def _scrollbar(parent, widget) -> ttk.Scrollbar:
        bar = ttk.Scrollbar(parent, orient="vertical", command=widget.yview)
        widget.configure(yscrollcommand=bar.set)
        return bar

    @staticmethod
    def _wrap(label: ttk.Label) -> None:
        """Chú thích tự xuống dòng theo bề rộng thật của cửa sổ."""
        label.bind("<Configure>",
                   lambda e, w=label: w.configure(wraplength=max(e.width - 8, 220)))

    def _sync_speaker_file(self) -> None:
        """Ô "Lưu cho trình phát" chỉ bấm được khi đang nhận người nói và đã cài thư viện."""
        usable = self.speakers_installed and self.var_speakers.get()
        self.chk_speaker_file.state(["!disabled"] if usable else ["disabled"])

    # ----- điều hướng -----------------------------------------------------

    def _navigate(self, page: str) -> None:
        if page in COLUMNS and page != self.mode:
            if self._running():
                self._log(f"Đang chạy chế độ {PAGES[self.run_mode][0]}, "
                          f"chờ xong rồi hãy chuyển.", "warn")
                return
            self.mode = page
            self.settings.mode = page
            self._apply_mode()
        self._show_page(page)

    def _show_page(self, page: str) -> None:
        self.page = page
        title, lead = PAGES[page]
        self.var_title.set(title)
        self.var_lead.set(lead)
        for frame in (self.mode_view, self.asr_page, self.gemini_page):
            frame.grid_remove()
        if page in COLUMNS:
            self.mode_view.grid(row=0, column=0, sticky="nsew")
            self.folder_bar.grid()
        else:
            (self.asr_page if page == "asr" else self.gemini_page).grid(
                row=0, column=0, sticky="nsew")
            self.folder_bar.grid_remove()
        self.sidebar.set_page(page, self.mode)

    def _apply_mode(self) -> None:
        """Đổi mọi thứ phụ thuộc chế độ: thẻ tuỳ chọn, cột bảng, quy trình, nút."""
        if self.mode == "docx":
            self.opts_srt.grid_remove()
            self.opts_docx.grid(row=0, column=0, sticky="ew")
        else:
            self.opts_docx.grid_remove()
            self.opts_srt.grid(row=0, column=0, sticky="ew")
        (a, title_a), (b, title_b) = COLUMNS[self.mode]
        self.tree.heading("a", text=title_a)
        self.tree.heading("b", text=title_b)
        self.btn_start.configure(text=START_LABEL[self.mode])
        self.var_hint.set(
            "Tích ô để chọn file, kéo dòng để đổi thứ tự." if self.mode == "docx" else
            "Tích ô để chọn video, kéo dòng để đổi thứ tự.")
        self._refresh_steps()
        self._render_tree()

    def _refresh_steps(self) -> None:
        if self._running():
            return
        self.sidebar.set_steps(steps_for(self.mode, self.var_translate.get(),
                                         self.var_doc_summary.get(),
                                         self.var_doc_magazine.get(), self._source()))

    # ----- nguồn phụ đề ---------------------------------------------------

    def _source(self) -> str:
        return dict(SOURCES).get(self.var_source.get(), "speech")

    def _apply_source(self) -> None:
        """Nút khoanh vùng chỉ dùng được khi đọc chữ trên hình."""
        ocr_on = self._source() == "ocr"
        self.btn_region.state(["!disabled"] if ocr_on else ["disabled"])
        self.var_region.set(self.ocr_region.describe() if ocr_on else "")
        self._refresh_steps()
        self._refresh_advice()

    def _region_video(self) -> Path | None:
        """Video để lấy khung hình: video đầu tiên đang tích trong bảng."""
        keys = [key for key in self._mode_keys() if key not in self.unpicked] or self._mode_keys()
        return Path(keys[0]) if keys else None

    def _pick_region(self) -> None:
        video = self._region_video()
        if video is None:
            messagebox.showinfo("Chọn vùng phụ đề", "Chọn thư mục có video trước đã.",
                                parent=self.master)
            return
        try:
            chosen = pick_region(self.master, video, self.ocr_region,
                                 dict(LANGUAGES).get(self.var_language.get()))
        except ocr_mod.OCRError as exc:
            messagebox.showerror("Chọn vùng phụ đề", str(exc), parent=self.master)
            return
        if chosen is not None:
            self.ocr_region = chosen
            self.var_region.set(chosen.describe())
            self._log(f"Vùng phụ đề: {chosen.describe()}.")

    # ----- quét thư mục ---------------------------------------------------

    def _start_scan(self) -> None:
        """Quét ở thread riêng - thư mục trên ổ mạng có thể mất vài giây."""
        self.scan_generation += 1
        token = self.scan_generation

        folder = self.var_dir.get().strip()
        if not folder:
            self.entries, self.order = [], []
            self._render_tree()
            self.var_summary.set(self.empty_summary)
            return

        self.var_summary.set("Đang quét…")
        recursive = self.var_recursive.get()

        def work() -> None:
            try:
                self.scan_results.put((token, scan_entries(Path(folder), recursive=recursive,
                                                           documents=True)))
            except Exception as exc:
                self.scan_results.put((token, exc))

        threading.Thread(target=work, daemon=True).start()

    def _apply_scan(self, token: int, result: list[Entry] | Exception) -> None:
        if token != self.scan_generation:
            return  # kết quả của lần quét đã bị thay thế

        self.cells.clear()
        self.finished = {"srt": {}, "docx": {}}
        if isinstance(result, Exception):
            self.pending_drop = None
            self.entries, self.order = [], []
            self.by_path.clear()
            self._render_tree()
            self.var_summary.set(f"Không quét được: {result}")
            return

        seen = set(self.order)
        self.entries = result
        self.by_path = {str(e.video): e for e in result}
        self.meter_mode = "folder"
        self.order = [str(e.video) for e in result]
        self.unpicked &= set(self.order)
        # File văn bản lẻ mới thấy lần đầu thì chưa tích: thư mục có thể lẫn tài
        # liệu khác không liên quan, đừng gửi nhầm cho AI.
        self.unpicked |= {str(e.video) for e in result
                          if e.kind != "video" and str(e.video) not in seen}
        for entry in result:
            self._state_from_disk(entry)
        self._apply_drop()
        self._render_tree()

    def _state_from_disk(self, entry: Entry) -> None:
        """Đọc lại tình trạng các file từ đĩa thay vì suy đoán."""
        key = str(entry.video)
        has_stt, has_srt = has_subtitle(entry.stt), has_subtitle(entry.srt)
        has_txt = bool(entry.txt) and has_subtitle(entry.txt)
        has_docx = bool(entry.docx) and has_subtitle(entry.docx)

        cells = self.cells.setdefault(key, {})
        cells["srt"] = (HAVE, "have") if has_srt else (TODO, "todo")
        if has_stt:
            cells["stt"] = (HAVE, "have")
        elif has_srt:
            # App có thể đã dọn sau khi dịch, cũng có thể phụ đề do nơi khác làm.
            cells["stt"] = (NONE, "have")
        else:
            cells["stt"] = (TODO, "todo")
        cells["txt"] = (HAVE, "have") if has_txt else (TODO, "todo")
        if entry.kind == "docx":
            cells["txt"] = (FROM_DOCX, "have")      # không cần .txt: lấy chữ từ chính file
        cells["docx"] = (HAVE, "have") if has_docx else (TODO, "todo")
        self.finished["srt"][key] = has_srt
        self.finished["docx"][key] = has_docx

    # ----- bảng -----------------------------------------------------------

    def _cell(self, key: str, column: str) -> tuple[str, str]:
        return self.cells.get(key, {}).get(column, (TODO, "todo"))

    def _row_status(self, key: str) -> str:
        """Trạng thái cho chấm màu của chế độ đang mở. "wait" là đã có bản trung
        gian (.stt hoặc .txt), chỉ còn thiếu bước sau."""
        (a, _), (b, _) = COLUMNS[self.mode]
        a_text, a_tag = self._cell(key, a)
        _, b_tag = self._cell(key, b)
        for tag in ("error", "running", "todo"):
            if tag in (a_tag, b_tag):
                if tag == "todo" and a_tag == "have" and a_text != NONE:
                    return "wait"
                return tag
        return "have"

    def _row_look(self, key: str, position: int) -> tuple[tk.PhotoImage, tuple]:
        status = self._row_status(key)
        zebra = "odd" if position % 2 else "even"
        return self.dots[(key not in self.unpicked, status)], (zebra, status)

    def _is_done(self, key: str, mode: str | None = None) -> bool:
        return self.finished[mode or self.mode].get(key, False)

    def _in_mode(self, key: str) -> bool:
        """File văn bản lẻ chỉ thuộc chế độ văn bản."""
        entry = self.by_path.get(key)
        return entry is not None and (self.mode == "docx" or entry.kind == "video")

    def _mode_keys(self) -> list[str]:
        return [key for key in self.order if self._in_mode(key)]

    def _visible_keys(self) -> list[str]:
        only_todo = self.var_only_todo.get()
        return [key for key in self._mode_keys() if not (only_todo and self._is_done(key))]

    def _render_tree(self) -> None:
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        (a, _), (b, _) = COLUMNS[self.mode]

        for position, key in enumerate(self._visible_keys()):
            entry = self.by_path.get(key)
            if entry is None:
                continue
            image, tags = self._row_look(key, position)
            self.tree.insert(
                "", "end", iid=key, image=image, tags=tags,
                values=(self.order.index(key) + 1, entry.relative, format_size(entry.size),
                        self._cell(key, a)[0], self._cell(key, b)[0]),
            )

        for key in selected:
            if self.tree.exists(key):
                self.tree.selection_set(key)
        self._update_heading_mark()
        self._show_empty_state()
        self._update_summary()
        self._preview_selected()

    def _show_empty_state(self) -> None:
        if self.tree.get_children():
            self.empty.place_forget()
            return
        self.var_empty_title.set("Chưa có video nào")
        if not self.var_dir.get().strip():
            self.var_empty.set("Chọn thư mục chứa video để bắt đầu.")
        elif not self._mode_keys():
            self.var_empty.set("Thư mục này không có file video nào." if self.mode == "srt"
                               else "Thư mục này không có video, .txt hay .docx nào.")
        else:
            self.var_empty_title.set("Đã xong hết")
            self.var_empty.set("Mọi video đều đã có phụ đề." if self.mode == "srt"
                               else "Mọi video đều đã có tài liệu .docx.")
        self.empty.place(relx=0.5, rely=0.5, anchor="center")

    def _update_summary(self) -> None:
        keys = self._mode_keys()
        if not keys:
            if self.var_dir.get().strip():
                self.var_summary.set("Không có video nào trong thư mục")
            self._update_meter()
            return

        total = len(keys)
        size = format_size(sum(self.by_path[key].size for key in keys))
        texts = sum(1 for key in keys if self.by_path[key].kind != "video")
        done = sum(1 for key in keys if self._is_done(key))
        middle = "stt" if self.mode == "srt" else "txt"
        waiting = sum(1 for key in keys
                      if not self._is_done(key) and self._cell(key, middle)[0] == HAVE)

        noun = f"{total - texts} video" + (f", {texts} file văn bản" if texts else "")
        text = f"{noun} ({size}): {done} xong, {total - done} chưa"
        if waiting:
            text += (f", {waiting} chờ dịch" if self.mode == "srt"
                     else f", {waiting} đã có .txt")
        picked = sum(1 for key in keys if key not in self.unpicked)
        if picked < total:
            text += f" · chọn {picked}"
        self.var_summary.set(text)
        self._update_meter()

    def _set_state(self, path: Path | None, column: str, text: str, tag: str,
                   done: bool | None = None) -> None:
        """Cập nhật một ô trạng thái. ``column``: stt, srt, txt hoặc docx."""
        if path is None:
            return
        key = str(path)
        self.cells.setdefault(key, {})[column] = (text, tag)
        mode = "srt" if column in ("stt", "srt") else "docx"
        if done is not None:
            self.finished[mode][key] = done

        if mode == self.mode and self.tree.exists(key):
            status = self._row_status(key)
            if self.var_only_todo.get() and self._is_done(key) \
                    and status not in ("running", "error"):
                self.tree.delete(key)
                self._update_summary()
                return
            (a, _), _ = COLUMNS[mode]
            image, tags = self._row_look(key, self.tree.index(key))
            self.tree.set(key, "a" if column == a else "b", text)
            self.tree.item(key, image=image, tags=tags)
            self.tree.see(key)
        self._update_summary()

    # ----- đổi thứ tự -----------------------------------------------------

    def _sync_order(self) -> None:
        """Đưa thứ tự đang hiện trên bảng về lại danh sách đầy đủ.

        Lúc đang bật bộ lọc thì bảng chỉ có một phần; những dòng bị ẩn giữ
        nguyên chỗ cũ, nên chỉ hoán các vị trí mà dòng đang hiện chiếm giữ.
        """
        visible = list(self.tree.get_children())
        if not visible:
            return
        shown = set(visible)
        slots = [i for i, key in enumerate(self.order) if key in shown]
        for slot, key in zip(slots, visible):
            self.order[slot] = key

        for position, key in enumerate(visible):
            image, tags = self._row_look(key, position)
            self.tree.set(key, "no", self.order.index(key) + 1)
            self.tree.item(key, image=image, tags=tags)

    def _drag_start(self, event) -> None:
        if self.tree.identify_region(event.x, event.y) == "heading":
            return
        row = self.tree.identify_row(event.y)
        if row and self.tree.identify_column(event.x) == "#0":     # cột ô tích
            self._toggle_pick(row)
            self._dragging = None
            return
        self._dragging = row or None

    def _drag_move(self, event) -> None:
        if self._dragging is None:
            return
        target = self.tree.identify_row(event.y)
        if target and target != self._dragging:
            self.tree.move(self._dragging, "", self.tree.index(target))

    def _drag_end(self, _event) -> None:
        if self._dragging is None:
            return
        self._dragging = None
        self._sync_order()

    def _nudge(self, step: int) -> None:
        chosen = self.tree.selection()
        if not chosen:
            return
        key = chosen[0]
        target = self.tree.index(key) + step
        if 0 <= target < len(self.tree.get_children()):
            self.tree.move(key, "", target)
            self._sync_order()
            self.tree.see(key)

    def _reset_order(self) -> None:
        self.order = [str(e.video) for e in self.entries]
        self._render_tree()

    def merge_order(self) -> list[Path]:
        """File đã tích của chế độ đang mở, theo thứ tự đang hiện trên bảng."""
        return [self.by_path[key].video for key in self._mode_keys()
                if key not in self.unpicked]

    # ----- mở file kết quả ------------------------------------------------

    def _current_key(self) -> str | None:
        selected = self.tree.selection()
        return selected[0] if selected else (self.tree.focus() or None)

    def _output_of(self, key: str) -> Path | None:
        entry = self.by_path.get(key)
        if entry is None:
            return None
        return entry.srt if self.mode == "srt" else entry.docx

    # ----- xem trước ------------------------------------------------------

    def _preview_hint(self, entry: Entry) -> str:
        if (self.mode == "srt" and self.var_translate.get() and not self.var_keep_stt.get()
                and has_subtitle(entry.srt) and not has_subtitle(entry.stt)):
            return "Bật “Giữ bản nguyên ngữ .stt” để xem song song bản gốc và bản dịch."
        return ""

    def _preview_key(self, key: str | None, auto: bool = False) -> None:
        if not hasattr(self, "preview"):
            return
        entry = self.by_path.get(key) if key else None
        if entry is None or not self._in_mode(key):
            if not auto:
                self.preview.clear(mode=self.mode)
            return
        self.preview.show(entry, self.mode, self._preview_hint(entry), auto=auto)

    def _preview_selected(self) -> None:
        self._preview_key(self._current_key())

    def _preview_finished(self, path) -> None:
        """Một file vừa xong: hiện nó nếu chưa chọn dòng nào, vẽ lại nếu đang xem nó."""
        key = str(path)
        current = self._current_key()
        if current is None or current == key or current not in self.by_path:
            self._preview_key(key, auto=True)

    def _open_output(self, key: str | None = None) -> None:
        """Mở file kết quả của dòng đang chọn: .srt hay .docx tuỳ chế độ."""
        key = key or self._current_key()
        output = self._output_of(key) if key else None
        if output is None:
            messagebox.showinfo("Chưa chọn dòng", "Bấm chọn một dòng trong bảng trước.")
            return
        if not has_subtitle(output):
            messagebox.showinfo("Chưa có file", f"Chưa có {output.name}. Chạy xong rồi mở.")
            return
        _open_path(output)

    def _open_folder(self) -> None:
        """Mở thư mục chứa kết quả, chọn sẵn file của dòng đang chọn."""
        key = self._current_key()
        output = self._output_of(key) if key else None
        if output is not None:
            target = output if has_subtitle(output) else self.by_path[key].video
            _open_path(target, select=True)
            return
        folder = Path(self.var_dir.get().strip())
        if not folder.is_dir():
            messagebox.showinfo("Chưa chọn thư mục", "Chọn thư mục ở trên trước.")
            return
        _open_path(folder)

    def _on_double_click(self, event) -> None:
        # Bấm đúp vào ô tích chỉ là bấm hai lần ô tích, không mở file.
        if self.tree.identify_column(event.x) == "#0":
            return
        key = self.tree.identify_row(event.y)
        if key:
            self._open_output(key)

    # ----- chọn video cần làm ---------------------------------------------

    def _toggle_pick(self, key: str) -> None:
        if self._running():
            return
        self.unpicked.symmetric_difference_update({key})
        if self.tree.exists(key):
            image, _ = self._row_look(key, self.tree.index(key))
            self.tree.item(key, image=image)
        self._update_heading_mark()
        self._update_summary()

    def _toggle_all(self) -> None:
        keys = set(self._mode_keys())
        if self._running() or not keys:
            return
        if keys & self.unpicked:
            self.unpicked -= keys
        else:
            self.unpicked |= keys
        for position, key in enumerate(self.tree.get_children()):
            image, _ = self._row_look(key, position)
            self.tree.item(key, image=image)
        self._update_heading_mark()
        self._update_summary()

    def _update_heading_mark(self) -> None:
        all_picked = not (set(self._mode_keys()) & self.unpicked)
        self.tree.heading("#0", image=self.heading_marks[all_picked])

    # ----- API key --------------------------------------------------------

    def _read_keys(self) -> list[str]:
        """Danh sách key hiện tại. Lúc đang che thì lấy từ bộ nhớ, không đọc ô."""
        if not self.keys_hidden:
            raw = self.keys_box.get("1.0", "end")
            self._keys = [line.strip() for line in raw.splitlines() if line.strip()]
        return list(self._keys)

    def _show_keys(self, hidden: bool) -> None:
        if hidden and not self.keys_hidden:
            self._read_keys()          # chốt nội dung trước khi che

        self.keys_hidden = hidden
        self.keys_box.configure(state="normal")
        self.keys_box.delete("1.0", "end")
        shown = [mask_key(k) for k in self._keys] if hidden else list(self._keys)
        self.keys_box.insert("1.0", "\n".join(shown))
        self.keys_box.configure(state="disabled" if hidden else "normal")
        self.btn_eye.configure(text="Hiện key" if hidden else "Ẩn key")
        self._refresh_advice()

    def _toggle_key_visibility(self) -> None:
        self._show_keys(not self.keys_hidden)

    def _refresh_models(self) -> None:
        """Hỏi thẳng Google danh sách model thật thay vì tin vào danh sách chết."""
        keys = self._read_keys()
        if not keys:
            messagebox.showinfo("Chưa có key", "Dán ít nhất một API key vào ô trên.")
            return

        self.btn_models.configure(state="disabled")
        self._log("Đang lấy danh sách model từ Google…")

        def work() -> None:
            try:
                self.model_results.put(fetch_models(keys))
            except Exception as exc:
                self.model_results.put(exc)

        threading.Thread(target=work, daemon=True).start()

    def _apply_models(self, result: tuple[list[str], str] | Exception) -> None:
        self.btn_models.configure(state="normal")
        if isinstance(result, Exception):
            self._log(f"Không lấy được danh sách model: {result}", "error")
            return

        models, note = result
        self.combo_gemini.configure(values=models)
        self._log(note, "success")

        current = self.var_gemini_model.get().strip()
        if current not in models and models:
            self.var_gemini_model.set(models[0])
            self._log(f"'{current}' không có trong danh sách, đã chọn {models[0]}.", "warn")

    def _refresh_local_models(self) -> None:
        url = self.var_local_url.get().strip() or LOCAL_URL
        self.btn_local_models.configure(state="disabled")
        self._log(f"Đang hỏi danh sách model ở {url}…")

        def work() -> None:
            try:
                self.local_results.put(list_local_models(url))
            except Exception as exc:
                self.local_results.put(exc)

        threading.Thread(target=work, daemon=True).start()

    def _apply_local_models(self, result: list[str] | Exception) -> None:
        self.btn_local_models.configure(state="normal")
        if isinstance(result, Exception):
            self._log(f"Không lấy được danh sách model: {result}", "error")
            return
        models = list(result)
        self.combo_local.configure(values=models)
        if not models:
            self._log("Máy chủ chưa có model chat nào. Tải một model trong LM Studio.", "warn")
            return
        self._log(f"Có {len(models)} model trên máy. Model đang nạp (nếu có) đứng đầu.",
                  "success")
        if not self.var_local_model.get().strip():
            self.var_local_model.set(models[0])

    def _check_local(self) -> None:
        url = self.var_local_url.get().strip() or LOCAL_URL
        self.btn_check_local.configure(state="disabled")
        self._log(f"Đang kiểm tra {url}…")

        def work() -> None:
            ok, note = check_server(url)
            self.events.put(pipeline.Event(kind="local_checked",
                                           level="success" if ok else "error", message=note))

        threading.Thread(target=work, daemon=True).start()

    def _check_keys(self) -> None:
        keys = self._read_keys()
        if not keys:
            messagebox.showinfo("Chưa có key", "Dán ít nhất một API key vào ô trên.")
            return

        self.btn_check_keys.configure(state="disabled")
        self._log(f"Đang kiểm tra {len(keys)} key…")

        def work() -> None:
            for position, key in enumerate(keys, start=1):
                tail = key[-4:] if len(key) >= 4 else "????"
                ok, note = check_key(key)
                self.events.put(pipeline.Event(
                    kind="log", level="success" if ok else "error",
                    message=f"key #{position} (…{tail}): {note}"))
            self.events.put(pipeline.Event(kind="keys_checked"))

        threading.Thread(target=work, daemon=True).start()

    # ----- đồng bộ với Settings -------------------------------------------

    @staticmethod
    def _language_label(code: str | None) -> str:
        return next((label for label, lang in LANGUAGES if lang == code), LANGUAGES[0][0])

    def _apply_settings(self) -> None:
        s = self.settings
        self.var_dir.set(s.input_dir)
        self.var_recursive.set(s.recursive)
        self.var_overwrite.set(s.overwrite)
        self.var_model.set(s.model if s.model in MODELS else MODELS[0])
        self.var_compute.set(s.compute_type if s.compute_type in COMPUTE_TYPES else "float16")
        self.var_batch.set(s.batch_size)
        self.var_vad.set(s.vad_filter)
        self.var_gap_fill.set(s.vad_gap_fill)
        self.var_separate.set(s.vocal_separation)
        self.var_speakers.set(s.speaker_detection)
        self.var_speaker_file.set(s.speaker_export)
        self.var_ai_after.set(s.ai_after_all)
        self.preview.set_volume(max(0, min(100, int(s.preview_volume))), bool(s.preview_muted))
        self.var_source.set(next((label for label, code in SOURCES
                                  if code == s.subtitle_source), SOURCES[0][0]))
        self.ocr_region = ocr_mod.Region.from_list(s.ocr_region)
        self.var_filter.set(s.filter_hallucinations)
        self.var_model_dir.set(s.model_dir)
        self.var_translate.set(s.translate_enabled)
        self.var_keep_stt.set(s.keep_stt)
        self.var_translate_batch.set(s.translate_batch_size)
        self.var_gemini_model.set(s.gemini_model or DEFAULT_GEMINI_MODEL)
        self.var_provider.set("local" if s.ai_provider == "local" else "gemini")
        self.var_local_url.set(s.local_url or LOCAL_URL)
        self.var_local_model.set(s.local_model)
        self.var_doc_summary.set(s.doc_summary)
        self.var_doc_magazine.set(s.doc_magazine)

        self.prompt_box.delete("1.0", "end")
        self.prompt_box.insert("1.0", s.translate_prompt)
        self.notes_box.delete("1.0", "end")
        self.notes_box.insert("1.0", s.doc_notes)

        self._keys = list(s.gemini_keys)
        self._show_keys(s.hide_keys and bool(self._keys))

        self.var_language.set(self._language_label(s.language))
        self.var_doc_language.set(self._language_label(s.doc_language))
        self.var_variant.set(next(
            (label for label, code in CHINESE_VARIANTS if code == s.chinese_variant),
            CHINESE_VARIANTS[0][0]))

        for var in (self.var_language, self.var_doc_language, self.var_model,
                    self.var_translate, self.var_gemini_model, self.var_provider):
            var.trace_add("write", lambda *_: self._refresh_advice())
        for var in (self.var_translate, self.var_doc_summary, self.var_doc_magazine):
            var.trace_add("write", lambda *_: self._refresh_steps())
        self._apply_provider()
        self._apply_mode()
        self._apply_source()
        self._refresh_advice()

    def _collect_settings(self) -> Settings:
        s = self.settings
        s.input_dir = self.var_dir.get().strip()
        s.recursive = self.var_recursive.get()
        s.overwrite = self.var_overwrite.get()
        s.model = self.var_model.get()
        s.compute_type = self.var_compute.get()
        try:
            s.batch_size = max(1, int(self.var_batch.get()))
        except (tk.TclError, ValueError):
            s.batch_size = 8
        s.vad_filter = self.var_vad.get()
        s.vad_gap_fill = self.var_gap_fill.get()
        s.vocal_separation = self.var_separate.get()
        s.speaker_detection = self.var_speakers.get()
        s.speaker_export = self.var_speaker_file.get()
        s.ai_after_all = self.var_ai_after.get()
        s.preview_volume, s.preview_muted = self.preview.volume, self.preview.muted
        s.subtitle_source = self._source()
        s.ocr_region = self.ocr_region.to_list()
        s.filter_hallucinations = self.var_filter.get()
        s.model_dir = self.var_model_dir.get().strip()
        s.translate_enabled = self.var_translate.get()
        s.keep_stt = self.var_keep_stt.get()
        try:
            s.translate_batch_size = max(10, int(self.var_translate_batch.get()))
        except (tk.TclError, ValueError):
            s.translate_batch_size = 200
        s.gemini_keys = self._read_keys()
        s.gemini_model = self.var_gemini_model.get().strip() or DEFAULT_GEMINI_MODEL
        s.ai_provider = self.var_provider.get()
        s.local_url = self.var_local_url.get().strip() or LOCAL_URL
        s.local_model = self.var_local_model.get().strip()
        s.translate_prompt = self.prompt_box.get("1.0", "end").strip()
        s.language = dict(LANGUAGES).get(self.var_language.get())
        s.doc_language = dict(LANGUAGES).get(self.var_doc_language.get())
        s.doc_summary = self.var_doc_summary.get()
        s.doc_magazine = self.var_doc_magazine.get()
        s.doc_notes = self.notes_box.get("1.0", "end").strip()
        s.chinese_variant = dict(CHINESE_VARIANTS).get(self.var_variant.get(), "s")
        s.mode = self.mode
        s.hide_keys = self.keys_hidden
        return s

    def _refresh_advice(self) -> None:
        """Dòng gợi ý dưới ô ngôn ngữ: model có hợp không, có thiếu key không."""
        if not hasattr(self, "lbl_advice_docx"):
            return
        model = self.var_model.get()
        has_keys = self._uses_local() or bool(self._keys) or (
            not self.keys_hidden and self.keys_box.get("1.0", "end").strip())

        text, level = model_advice(dict(LANGUAGES).get(self.var_language.get()), model)
        if self._source() == "ocr":
            text, level = ("Đọc phụ đề in sẵn trên hình, không nghe tiếng. Khoanh vùng phụ đề "
                           "một lần cho cả thư mục; chỉ giữ dòng đúng Ngôn ngữ nói, nên dòng "
                           "dịch kèm bên dưới (tiếng Anh, Bồ Đào Nha...) tự bị bỏ.",
                           "info" if ocr_mod.available() else "warn")
            if not ocr_mod.available():
                text = "Chưa cài RapidOCR. " + ocr_mod.INSTALL_HINT
        if self.var_translate.get() and not has_keys:
            text, level = ("Bật dịch nhưng chưa có API key Gemini. Thêm ở trang Mô hình AI, "
                           "hoặc chọn LLM trên máy.", "warn")
        self.lbl_advice_srt.configure(
            text=text, style="CardWarn.TLabel" if level == "warn" else "CardHint.TLabel")

        text, level = model_advice(dict(LANGUAGES).get(self.var_doc_language.get()), model)
        if level != "warn":
            text = ("Ra hai file cạnh video: .txt (chép lời thô) và .docx (đã biên tập). "
                    "File .txt, .docx không có video đi kèm cũng nằm trong bảng, chưa tích: "
                    ".txt được biên tập như bản chép lời; .docx chỉ tóm tắt và dàn trang "
                    "lại, ghi ra bản “(dàn trang)”, không đè bản gốc.")
        if not has_keys:
            text, level = ("Cần API key Gemini để biên tập. Thêm ở trang Mô hình AI, hoặc "
                           "chọn LLM trên máy.", "warn")
        self.lbl_advice_docx.configure(
            text=text, style="CardWarn.TLabel" if level == "warn" else "CardHint.TLabel")

    # ----- hành động ------------------------------------------------------

    def _pick_dir(self) -> None:
        chosen = filedialog.askdirectory(title="Chọn thư mục chứa video",
                                         initialdir=self.var_dir.get() or None)
        if chosen:
            self.pending_drop = None
            self.var_dir.set(chosen)
            self._start_scan()

    # ----- kéo thả --------------------------------------------------------

    def _setup_drop(self) -> None:
        """Nhận thư mục, file kéo từ Explorer thả vào bất kỳ chỗ nào trong cửa sổ."""
        kind = dropping.enable(self.master)
        if kind is None:
            return
        try:
            # Đăng ký trên khung App (phủ kín cửa sổ): tk.Tk thường không có các
            # hàm kéo thả, chỉ widget con mới có.
            self.drop_target_register(kind)
            self.dnd_bind("<<DropEnter>>", self._drop_action)
            self.dnd_bind("<<DropPosition>>", self._drop_action)
            self.dnd_bind("<<Drop>>", self._on_drop)
        except tk.TclError:
            return
        self.empty_summary = "Chưa chọn thư mục. Kéo thả thư mục hoặc video vào đây."
        if not self.var_dir.get().strip():
            self.var_summary.set(self.empty_summary)

    def _drop_action(self, _event) -> str:
        # Đang chạy thì con trỏ hiện dấu cấm ngay từ lúc kéo vào.
        return "refuse_drop" if self._running() else "copy"

    def _on_drop(self, event) -> str:
        if self._running():
            self._log("Đang chạy, chờ xong hoặc bấm Dừng rồi hãy kéo thả.", "warn")
            return "refuse_drop"
        paths = [Path(item) for item in self.tk.splitlist(event.data)]
        # Explorer chờ hàm này trả về mới thả chuột ra: hỏi sau, kẻo treo cả Explorer.
        self.after(20, lambda: self._handle_drop(paths))
        return "copy"

    def _handle_drop(self, paths: list[Path]) -> None:
        if self._running():
            self._log("Đang chạy, chờ xong hoặc bấm Dừng rồi hãy kéo thả.", "warn")
            return
        plan = dropping.plan_drop(paths)
        if plan.ignored:
            self._log(f"Bỏ qua {len(plan.ignored)} mục không dùng được: "
                      f"{dropping.describe(plan.ignored)}.", "warn")
        if plan.error:
            messagebox.showwarning("Không dùng được", plan.error, parent=self.master)
            return

        current = self.var_dir.get().strip()
        same = bool(current) and dropping.key_of(current) == dropping.key_of(plan.folder)
        if not plan.files:
            note = "Đang dùng thư mục này rồi, bấm để quét lại." if same else (
                "Quét video trong thư mục này"
                + (" và các thư mục con." if self.var_recursive.get() else "."))
            if dropping.ask(self.master, "Kéo thả thư mục", "Dùng thư mục này?",
                            f"{plan.folder}\n{note}", ["Dùng thư mục này"]) is None:
                return
            self.pending_drop = None
            self._use_folder(plan.folder, recursive=False)
            return

        count = len(plan.files)
        lines = [dropping.describe(plan.files)]
        if plan.documents and self.mode != "docx":
            lines.append("Toàn file .txt/.docx nên chuyển sang chế độ Văn bản.")
        # Bảng đang hiện sẵn các file này thì cho chọn thêm vào hay chỉ làm chúng.
        covered = same and (not plan.recursive or self.var_recursive.get())
        if covered:
            choice = dropping.ask(self.master, "Kéo thả file", f"Làm {count} file vừa thả?",
                                  "\n".join(lines),
                                  ["Thêm vào các file đang tích", f"Chỉ làm {count} file này"])
            if choice is None:
                return
            only = choice == 1
        else:
            where = str(plan.folder) + (" (cả thư mục con)" if plan.recursive else "")
            if dropping.ask(self.master, "Kéo thả file",
                            f"Mở thư mục này và chỉ làm {count} file vừa thả?",
                            "\n".join([where] + lines), [f"Mở và làm {count} file này"]) is None:
                return
            only = True

        if plan.documents and self.mode != "docx":
            self._navigate("docx")
        self.pending_drop = ([dropping.key_of(f) for f in plan.files], only)
        self._use_folder(plan.folder, recursive=plan.recursive)

    def _use_folder(self, folder: Path, recursive: bool) -> None:
        self.var_dir.set(str(folder))
        if recursive:
            self.var_recursive.set(True)
        if self.page not in COLUMNS:
            self._show_page(self.mode)
        self._start_scan()

    def _apply_drop(self) -> None:
        """Quét xong thì tích đúng những file vừa thả."""
        if self.pending_drop is None:
            return
        keys, only = self.pending_drop
        self.pending_drop = None
        lookup = {dropping.key_of(key): key for key in self.order}
        found = [lookup[key] for key in keys if key in lookup]
        missing = len(keys) - len(found)
        if missing:
            self._log(f"{missing} file vừa thả không có trong bảng: bản “(dàn trang)”, "
                      f"hoặc .docx đã có .txt đi kèm.", "warn")
        self.order, self.unpicked = dropping.pick(self.order, self.unpicked, found, only)
        if found:
            self._log(f"Đã tích {len(found)} file vừa thả"
                      + (", bỏ tích các file khác." if only else "."))

    def _pick_model_dir(self) -> None:
        chosen = filedialog.askdirectory(
            title="Chọn thư mục lưu model",
            initialdir=resolve_model_dir(self.var_model_dir.get()))
        if chosen:
            self.var_model_dir.set(chosen)

    def _reset_model_dir(self) -> None:
        self.var_model_dir.set("")
        self._log(f"Thư mục model trở về mặc định: {default_model_dir()}")

    def _apply_preset(self, _event=None) -> None:
        text = dict(PROMPT_PRESETS).get(self.var_preset.get(), "")
        self.prompt_box.delete("1.0", "end")
        self.prompt_box.insert("1.0", text)

    def _on_language_change(self, mode: str) -> None:
        """Model distil chỉ biết tiếng Anh, tự đưa về large-v3 khi chọn tiếng khác."""
        var = self.var_language if mode == "srt" else self.var_doc_language
        code = dict(LANGUAGES).get(var.get())
        if code != "en" and self.var_model.get() in ENGLISH_ONLY_MODELS:
            self.var_model.set("large-v3")
            self._log("Model distil-* chỉ hiểu tiếng Anh, đã chuyển về large-v3.", "warn")
        self._refresh_advice()

    def _on_model_change(self, _event=None) -> None:
        if self.var_model.get() in ENGLISH_ONLY_MODELS:
            self._log("Model này chỉ hiểu tiếng Anh. Chế độ nào đang chọn ngôn ngữ khác "
                      "sẽ báo lỗi khi chạy.", "warn")
        self._refresh_advice()

    def _busy(self, busy: bool) -> None:
        for button in (self.btn_start, self.btn_translate, self.btn_label, self.btn_reedit,
                       self.btn_merge):
            button.configure(state="disabled" if busy else "normal")
        self.btn_stop.configure(state="normal" if busy else "disabled")

    def _running(self) -> bool:
        return self.worker is not None and self.worker.is_alive()

    def _folder_ready(self) -> bool:
        folder = self.var_dir.get().strip()
        if not folder or not Path(folder).is_dir():
            messagebox.showerror("Chưa có thư mục", "Chọn thư mục chứa video trước đã.")
            return False
        return True

    def _keys_ready(self, why: str) -> bool:
        if self._uses_local() or self._read_keys():
            return True
        messagebox.showerror("Chưa có API key", f"{why} cần API key Gemini. "
                             "Dán key vào trang Mô hình AI, hoặc chọn LLM chạy trên máy.")
        self._navigate("gemini")
        return False

    def _launch(self, action, status: str, mode: str) -> None:
        """Chuẩn bị rồi chạy một công việc dài ở thread riêng.

        Chỉ làm những video đang tích, theo đúng thứ tự trên bảng.
        """
        videos = self.merge_order()
        if not videos:
            messagebox.showinfo("Chưa chọn file", "Tích ít nhất một dòng trong danh sách.")
            return
        settings = self._collect_settings()
        settings.save()
        self.cancel.clear()
        self.run_mode = "srt" if mode == "speakers" else mode
        self.bar_file["value"] = 0
        self._busy(True)
        self.var_status.set(status)
        self._start_clock()
        self.sidebar.set_steps(steps_for(mode, settings.translate_enabled, settings.doc_summary,
                                         settings.doc_magazine, settings.subtitle_source))
        self._step("scan")

        def work() -> None:
            try:
                action(settings, emit=self.events.put, cancel=self.cancel, videos=videos)
            except Exception as exc:
                self.events.put(pipeline.Event(kind="finished", level="error",
                                               message=f"Dừng vì lỗi: {exc}"))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def _start(self) -> None:
        if self._running() or not self._folder_ready():
            return
        if self.mode == "docx":
            if not self._keys_ready("Biên tập văn bản"):
                return
            self._launch(pipeline.run_documents, "Đang chuẩn bị…", "docx")
        else:
            if self.var_translate.get() and not self._keys_ready("Dịch phụ đề"):
                return
            self._launch(pipeline.run, "Đang chuẩn bị…", "srt")

    def _translate_existing(self) -> None:
        if self._running() or not self._folder_ready() or not self._keys_ready("Dịch phụ đề"):
            return
        self._launch(pipeline.translate_existing, "Đang dịch…", "srt")

    def _label_speakers(self) -> None:
        """Lấy phụ đề có sẵn, chỉ nhận người nói. Không cần API key."""
        if self._running() or not self._folder_ready():
            return
        if not self.speakers_installed:
            messagebox.showinfo("Chưa cài thư viện", speakers_mod.INSTALL_HINT)
            return
        self._launch(pipeline.label_speakers, "Đang tìm phụ đề có sẵn…", "speakers")

    def _reedit_documents(self) -> None:
        if self._running() or not self._folder_ready() \
                or not self._keys_ready("Biên tập văn bản"):
            return

        def action(settings, emit, cancel, videos=None):
            return pipeline.run_documents(settings, emit=emit, cancel=cancel, from_text=True,
                                          videos=videos)

        self._launch(action, "Đang biên tập lại…", "docx")

    def _merge_videos(self) -> None:
        """Gộp video theo đúng thứ tự đang hiện trong bảng."""
        if self._running() or not self._folder_ready():
            return

        videos = [v for v in self.merge_order() if self.by_path[str(v)].kind == "video"]
        if len(videos) < 2:
            messagebox.showinfo("Chưa đủ video",
                                "Cần tích ít nhất hai video trong danh sách mới gộp được.")
            return

        try:
            _, can_copy, note = inspect(videos)
        except Exception as exc:
            messagebox.showerror("Không gộp được", str(exc))
            return

        suggested = default_output(Path(self.var_dir.get().strip()))
        order = "\n".join(f"  {i}. {v.name}" for i, v in enumerate(videos[:6], 1))
        if len(videos) > 6:
            order += f"\n  … còn {len(videos) - 6} file nữa"

        if not messagebox.askokcancel("Gộp video", (
                f"Nối {len(videos)} video theo thứ tự này:\n\n{order}\n\n{note}\n\n"
                f"Lưu vào:\n{suggested}")):
            return

        chosen = filedialog.asksaveasfilename(
            title="Lưu file gộp", defaultextension=".mp4",
            initialdir=str(suggested.parent), initialfile=suggested.name,
            filetypes=[("Video MP4", "*.mp4"), ("Tất cả", "*.*")])
        if not chosen:
            return

        self.cancel.clear()
        self.bar_file["value"] = 0
        self._busy(True)
        self._start_clock(total=1)
        self.var_file.set(_shorten(Path(chosen).name, 38))
        self.var_status.set(f"Đang gộp {len(videos)} video…")
        self._log(note, "info" if can_copy else "warn")
        output = Path(chosen)

        def work() -> None:
            def report(fraction: float) -> None:
                self.events.put(pipeline.Event(kind="file_progress", progress=fraction))

            try:
                result, summary = merge(videos, output, on_progress=report,
                                        should_cancel=self.cancel.is_set)
            except MergeCancelled:
                self.events.put(pipeline.Event(kind="finished", level="warn",
                                               message="Đã dừng, chưa gộp xong."))
                return
            except Exception as exc:
                self.events.put(pipeline.Event(kind="finished", level="error",
                                               message=f"Gộp hỏng: {exc}"))
                return

            self.events.put(pipeline.Event(kind="log", level="success", message=summary))
            self.events.put(pipeline.Event(kind="finished", level="success",
                                           message=f"Đã gộp xong: {result.name}"))

        self.worker = threading.Thread(target=work, daemon=True)
        self.worker.start()

    def _stop(self) -> None:
        self.cancel.set()
        self.btn_stop.configure(state="disabled")
        self.var_status.set("Đang dừng, chờ bước hiện tại xong…")

    # ----- đồng hồ và nhật ký ---------------------------------------------

    def _start_clock(self, total: int = 0) -> None:
        self.run_started = time.monotonic()
        self.started_at = datetime.now()
        self.finished_at: datetime | None = None
        self.run_total = total
        self.run_done = 0
        self.file_fraction = 0.0
        self.meter_mode = "run"
        self._tick()

    def _tick(self) -> None:
        if self.run_started is None or not self.winfo_exists():
            return
        self._update_meter()
        self.timer_job = self.after(1000, self._tick)

    def _stop_clock(self, succeeded: bool) -> None:
        if self.timer_job is not None:
            self.after_cancel(self.timer_job)
            self.timer_job = None
        if self.run_started is None:
            return
        self.elapsed_total = time.monotonic() - self.run_started
        self.finished_at = datetime.now()
        self.run_started = None
        self.meter_mode = "done" if succeeded else "stopped"
        self._update_meter()

    def _overall(self) -> float:
        if not self.run_total:
            return self.file_fraction
        return min(1.0, (self.run_done + self.file_fraction) / self.run_total)

    def _update_meter(self) -> None:
        """Vẽ lại vòng tiến độ và bốn ô số liệu theo đúng tình trạng hiện tại."""
        if not hasattr(self, "ring"):
            return
        mode = self.meter_mode
        tiles = self.tiles

        if mode == "folder":
            keys = self._mode_keys()
            total = len(keys)
            done = sum(1 for key in keys if self._is_done(key))
            noun = "video có phụ đề" if self.mode == "srt" else "file có tài liệu"
            if total:
                self.ring.show(done / total, f"{round(done / total * 100)}%",
                               f"{done} / {total} {noun}")
            else:
                self.ring.show(0.0, "—", "chưa có video")
            for key in tiles:
                tiles[key].set("—")
            return

        overall = self._overall()
        percent = f"{int(overall * 100)}%"
        if mode == "run":
            elapsed = time.monotonic() - self.run_started
            current = min(self.run_done + 1, self.run_total) if self.run_total else 1
            caption = (f"video {current} / {self.run_total}"
                       if self.run_total > 1 else "đang chạy")
            self.ring.show(overall, percent, caption)
            tiles["elapsed"].set(pipeline.format_duration(elapsed))
            tiles["started"].set(f"{self.started_at:%H:%M}")
            # Vài phần trăm đầu ước tính còn lệch nhiều, đừng đoán bừa.
            if overall >= 0.03:
                remaining = elapsed * (1 - overall) / overall
                tiles["remaining"].set("~" + pipeline.format_duration(remaining))
                eta = datetime.now().timestamp() + remaining
                tiles["finish"].set(datetime.fromtimestamp(eta).strftime("%H:%M"))
            else:
                tiles["remaining"].set("đang ước tính")
                tiles["finish"].set("—")
            return

        caption = "hoàn tất" if mode == "done" else "đã dừng"
        self.ring.show(1.0 if mode == "done" else overall,
                       "100%" if mode == "done" else percent, caption)
        tiles["elapsed"].set(pipeline.format_duration(self.elapsed_total))
        tiles["remaining"].set("0 giây" if mode == "done" else "—")
        tiles["started"].set(f"{self.started_at:%H:%M}")
        tiles["finish"].set(f"{self.finished_at:%H:%M}")

    def _step(self, key: str | None, state: str = "run") -> None:
        self.step_current = key
        self.sidebar.show_progress(key, state)

    def _clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _log(self, message: str, level: str = "info") -> None:
        self.log.configure(state="normal")
        self.log.insert("end", message + "\n", level)
        self.log.see("end")
        self.log.configure(state="disabled")

    # ----- nhận sự kiện từ thread xử lý -----------------------------------

    def _drain(self) -> None:
        if not self.winfo_exists():
            return  # cửa sổ đã đóng, đừng hẹn vòng kế tiếp
        for source, handler in ((self.scan_results, lambda r: self._apply_scan(*r)),
                                (self.model_results, self._apply_models),
                                (self.local_results, self._apply_local_models),
                                (self.events, self._handle)):
            try:
                while True:
                    handler(source.get_nowait())
            except queue.Empty:
                pass
        self.after(POLL_INTERVAL_MS, self._drain)

    def _handle(self, event: pipeline.Event) -> None:
        docx = event.mode == "docx"

        if event.kind == "scan":
            self.run_total = event.total
            self._update_meter()
            self._log(event.message, event.level)

        elif event.kind == "file_start":
            self.bar_file["value"] = 0
            self.file_fraction = 0.0
            self.var_file.set(_shorten(event.message, 38))
            if docx and event.stage == "transcribe":
                self.var_status.set("Đang nhận dạng lời nói…")
                self._set_state(event.path, "txt", "Đang nhận dạng…", "running")
            elif docx:
                self.var_status.set("AI đang biên tập…")
                self._set_state(event.path, "docx", "Đang biên tập…", "running")
            elif event.stage == "speakers":
                self.var_status.set("Đang nhận người nói…")
            elif event.stage == "translate":
                self.var_status.set("Đang dịch sang tiếng Việt…")
                self._set_state(event.path, "srt", "Đang dịch…", "running")
            else:
                self.var_status.set("Đang nhận dạng lời nói…")
                self._set_state(event.path, "stt", "Đang nhận dạng…", "running")
            self._step(event.stage)
            self._update_meter()

        elif event.kind == "stage":
            self.var_status.set(event.message)
            self._step(event.stage)
            if event.stage == "txt":
                self._set_state(event.path, "txt", HAVE, "have")
            labels = {"txt": "Chờ biên tập…", "edit": "Đang biên tập…",
                      "summary": "Đang tóm tắt…", "docx": "Đang ghi…"}
            self._set_state(event.path, "docx", labels.get(event.stage, "Đang làm…"),
                            "running")

        elif event.kind == "file_progress":
            self.bar_file["value"] = event.progress * 100
            self.file_fraction = event.progress
            self._update_meter()

        elif event.kind == "recognized":
            # "Nhận dạng hết rồi mới dịch": đã có .stt, chờ tới lượt dịch.
            self.bar_file["value"] = 100
            self._set_state(event.path, "stt", f"Xong · {event.cues} khối", "have")
            self._set_state(event.path, "srt", "Chờ dịch…", "wait")
            self._log(f"[{event.index}/{event.total}] {event.message}", event.level)
            self._preview_finished(event.path)

        elif event.kind == "translating":
            self.var_status.set("Đang dịch sang tiếng Việt…")
            self._step("translate")
            self._set_state(event.path, "srt", "Đang dịch…", "running")
            self._log(event.message, event.level)

        elif event.kind == "keys_checked":
            self.btn_check_keys.configure(state="normal")

        elif event.kind == "local_checked":
            self.btn_check_local.configure(state="normal")
            self._log(event.message, event.level)

        elif event.kind == "file_done":
            self.bar_file["value"] = 100
            self.run_done = event.index
            self.file_fraction = 0.0
            if docx:
                self._apply_doc_done(event)
            else:
                self._apply_file_done(event)
            self._log(f"[{event.index}/{event.total}] {event.message}", event.level)
            self._update_meter()
            if event.path is not None:
                self._preview_finished(event.path)

        elif event.kind == "finished":
            self.var_file.set("")
            self.var_status.set(event.message)
            self._log(event.message, event.level)
            succeeded = event.level == "success"
            self._stop_clock(succeeded=succeeded)
            self._busy(False)
            self._step(None, "done" if succeeded else "idle")

        else:
            self._log(event.message, event.level)

    def _apply_file_done(self, event: pipeline.Event) -> None:
        """Chế độ phụ đề: đổ kết quả một file vào hai cột trạng thái."""
        if event.stage == "speakers":
            return  # chỉ thêm file người nói, phụ đề không đổi
        only_translating = event.stage == "translate"

        if event.level == "error":
            column = "srt" if only_translating else "stt"
            self._set_state(event.path, column, "Lỗi", "error",
                            done=None if only_translating else False)
            return

        if event.translated == "failed":
            self._set_state(event.path, "stt", f"Xong · {event.cues} khối", "have")
            self._set_state(event.path, "srt", "Lỗi", "error")
            return

        self._step("srt")
        self._set_state(event.path, "srt", f"Xong · {event.cues} khối", "have", done=True)
        entry = self.by_path.get(str(event.path))
        if entry is not None:
            self._set_state(event.path, "stt",
                            HAVE if has_subtitle(entry.stt) else GONE, "have")

    def _apply_doc_done(self, event: pipeline.Event) -> None:
        """Chế độ văn bản: cột .txt và cột .docx."""
        if event.level == "error" and event.translated != "failed":
            self._set_state(event.path, "txt", "Lỗi", "error", done=False)
            self._set_state(event.path, "docx", TODO, "todo")
            return
        if event.translated == "failed":
            # Bản chép lời vẫn còn, chỉ hỏng bước AI.
            self._set_state(event.path, "txt", f"Xong · {event.cues} câu", "have")
            self._set_state(event.path, "docx", "Lỗi", "error", done=False)
            return
        self._set_state(event.path, "txt", HAVE, "have")
        self._set_state(event.path, "docx", f"Xong · {event.cues} đoạn", "have", done=True)

    def on_close(self) -> None:
        if self._running():
            if not messagebox.askokcancel("Đang chạy", "Đang xử lý dở. Thoát luôn?"):
                return
            self.cancel.set()
        self._collect_settings().save()
        self.master.destroy()


def main() -> int:
    root = tk.Tk()
    root.title("VideoOCR")

    # Vừa với màn hình thật thay vì cố định một kích thước có thể tràn ra ngoài.
    height = min(920, max(680, root.winfo_screenheight() - 140))
    width = min(1360, max(1120, root.winfo_screenwidth() - 120))
    root.geometry(f"{width}x{height}")
    root.minsize(1120, 680)

    app = App(root)
    root.protocol("WM_DELETE_WINDOW", app.on_close)
    root.mainloop()
    return 0
