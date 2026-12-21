"""Kéo thả thư mục hoặc file vào cửa sổ.

Thả thư mục thì hỏi có dùng thư mục đó không. Thả file thì mở thư mục chứa
chúng và tích đúng những file vừa thả. App vẫn làm việc theo thư mục như cũ,
kéo thả chỉ là đường tắt cho nút Chọn… và việc tích tay.
"""

from __future__ import annotations

import os
import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path
from tkinter import ttk

from . import theme
from .config import DOCX_SUFFIX, STT_SUFFIX, TXT_SUFFIX, VIDEO_EXTENSIONS

TEXT_SUFFIXES = (TXT_SUFFIX, DOCX_SUFFIX)
SUBTITLE_SUFFIXES = (".srt", STT_SUFFIX)


def available() -> bool:
    """tkinterdnd2 có cài không. Thiếu thì app vẫn chạy, chỉ không kéo thả được."""
    from importlib.util import find_spec
    return find_spec("tkinterdnd2") is not None


def enable(root: tk.Misc) -> str | None:
    """Nạp tkdnd vào cửa sổ gốc. Trả về hằng kiểu file để đăng ký, None nếu không được."""
    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD
        TkinterDnD._require(root)
    except Exception:          # thiếu thư viện, thiếu DLL, Tcl lạ: bỏ qua kéo thả
        return None
    return DND_FILES


def key_of(path: Path | str) -> str:
    """Khoá so sánh đường dẫn: Windows không phân biệt hoa thường và / với \\."""
    return os.path.normcase(os.path.abspath(str(path)))


def sibling_video(path: Path) -> Path | None:
    """Video cùng tên nằm cạnh file phụ đề hay văn bản, nếu có."""
    for suffix in sorted(VIDEO_EXTENSIONS):
        candidate = path.with_suffix(suffix)
        if candidate.is_file():
            return candidate
    return None


@dataclass
class DropPlan:
    folder: Path | None = None
    files: list[Path] = field(default_factory=list)  # rỗng: thả cả thư mục
    recursive: bool = False      # file nằm ở thư mục con của folder
    documents: bool = False      # toàn file .txt/.docx: chuyển sang chế độ Văn bản
    ignored: list[Path] = field(default_factory=list)
    error: str = ""


def plan_drop(paths: list[Path]) -> DropPlan:
    """Đoán người dùng muốn gì từ những thứ vừa thả."""
    folders = [p for p in paths if p.is_dir()]
    if folders:
        return DropPlan(folder=folders[0], ignored=[p for p in paths if p != folders[0]])

    files: list[Path] = []
    seen: set[str] = set()
    ignored: list[Path] = []
    texts = 0
    for path in paths:
        suffix = path.suffix.lower()
        target: Path | None = None
        if path.is_file():
            if suffix in VIDEO_EXTENSIONS:
                target = path
            elif suffix in TEXT_SUFFIXES:
                # Bản chép lời của một video thì trong bảng nằm chung dòng với video.
                target = sibling_video(path) or path
            elif suffix in SUBTITLE_SUFFIXES:
                target = sibling_video(path)
        if target is None:
            ignored.append(path)
            continue
        if key_of(target) in seen:
            continue
        seen.add(key_of(target))
        files.append(target)
        texts += suffix in TEXT_SUFFIXES

    if not files:
        return DropPlan(ignored=ignored, error=(
            "Không có video, .txt hay .docx nào trong những gì vừa thả."))

    parents = {key_of(f.parent) for f in files}
    try:
        folder = Path(os.path.commonpath([str(f.parent) for f in files]))
    except ValueError:         # khác ổ đĩa
        folder = None
    if folder is None or (len(parents) > 1 and folder.parent == folder):
        return DropPlan(ignored=ignored, error=(
            "Các file nằm ở nhiều nơi khác nhau. Kéo những file nằm trong cùng một "
            "thư mục thôi."))
    return DropPlan(folder=folder, files=files, recursive=len(parents) > 1,
                    documents=texts == len(files), ignored=ignored)


def pick(order: list[str], unpicked: set[str], keys: list[str],
         only: bool) -> tuple[list[str], set[str]]:
    """Tích các file vừa thả.

    only: chỉ làm những file này, bỏ tích mọi file khác và đưa chúng lên đầu bảng
    (giữ thứ tự của bảng, vì Explorer thả file theo thứ tự lộn xộn). Ngược lại thì
    chỉ tích thêm, không đụng gì khác.
    """
    wanted = set(keys)
    if not only:
        return list(order), unpicked - wanted
    front = [k for k in order if k in wanted]
    rest = [k for k in order if k not in wanted]
    return front + rest, set(rest)


def describe(paths: list[Path], limit: int = 3) -> str:
    names = [p.name for p in paths[:limit]]
    more = len(paths) - limit
    return ", ".join(names) + (f" và {more} file khác" if more > 0 else "")


class ChoiceDialog(tk.Toplevel):
    """Hộp thoại vài nút bấm. .result là chỉ số nút được bấm, None nếu huỷ."""

    def __init__(self, master, title: str, heading: str, message: str,
                 choices: list[str]) -> None:
        super().__init__(master, background=theme.SURFACE)
        self.title(title)
        self.transient(master)
        self.resizable(False, False)
        self.result: int | None = None

        body = ttk.Frame(self, style="Card.TFrame", padding=(18, 16, 18, 16))
        body.grid(row=0, column=0, sticky="nsew", padx=12, pady=12)
        ttk.Label(body, style="CardTitle.TLabel", text=heading, wraplength=460,
                  justify="left").grid(row=0, column=0, sticky="w")
        ttk.Label(body, style="CardHint.TLabel", text=message, wraplength=460,
                  justify="left").grid(row=1, column=0, sticky="w", pady=(4, 14))

        buttons = ttk.Frame(body, style="Card.TFrame")
        buttons.grid(row=2, column=0, sticky="e")
        ttk.Button(buttons, text="Huỷ", style="CardRounded.TButton",
                   command=self._cancel).grid(row=0, column=0, padx=(0, 6))
        for index, label in enumerate(choices):
            last = index == len(choices) - 1
            button = ttk.Button(buttons, text=label,
                                style="CardAccent.TButton" if last else "CardRounded.TButton",
                                command=lambda i=index: self._choose(i))
            button.grid(row=0, column=index + 1, padx=(0, 0 if last else 6))
            if last:
                button.focus_set()
                self.bind("<Return>", lambda _e, i=index: self._choose(i))

        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _e: self._cancel())
        self.update_idletasks()
        x = master.winfo_rootx() + (master.winfo_width() - self.winfo_reqwidth()) // 2
        y = master.winfo_rooty() + (master.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        self.grab_set()

    def _choose(self, index: int) -> None:
        self.result = index
        self._close()

    def _cancel(self) -> None:
        self.result = None
        self._close()

    def _close(self) -> None:
        self.grab_release()
        self.destroy()


def ask(master, title: str, heading: str, message: str, choices: list[str]) -> int | None:
    dialog = ChoiceDialog(master, title, heading, message, choices)
    master.wait_window(dialog)
    return dialog.result
