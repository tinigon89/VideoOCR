"""Khung Xem trước ở cột phải: đọc lại phụ đề hay bản chép lời để soát.

Chế độ Phụ đề có bản gốc (.stt) và bản dịch (.srt). Bản dịch giữ nguyên số khối
và mốc thời gian của bản gốc, nên xem song song được từng câu. Chế độ Văn bản có
bản chép lời (.txt) và bản đã biên tập (.docx).
"""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import ttk

from . import theme
from .scanner import Entry, has_subtitle
from .subtitle import Cue, parse_srt


@dataclass(frozen=True)
class View:
    key: str      # both, original, translated, srt, txt, docx
    label: str


BOTH = View("both", "Cả hai")
ORIGINAL = View("original", "Gốc")
TRANSLATED = View("translated", "Dịch")
TRANSCRIPT = View("txt", "Chép lời")
EDITED = View("docx", "Biên tập")


def views_for(entry: Entry, mode: str) -> list[View]:
    """Những cách xem có được với các file đang có trên đĩa. Cách đầu là mặc định."""
    if mode == "srt":
        stt, srt = has_subtitle(entry.stt), has_subtitle(entry.srt)
        if stt and srt:
            return [BOTH, ORIGINAL, TRANSLATED]
        if srt:
            # Chỉ có .srt: có thể là bản dịch (đã dọn .stt) hoặc bản gốc (không dịch).
            return [View("srt", entry.srt.name)]
        if stt:
            return [ORIGINAL]
        return []
    views = []
    if entry.txt is not None and has_subtitle(entry.txt):
        views.append(TRANSCRIPT)
    if entry.docx is not None and has_subtitle(entry.docx):
        views.append(EDITED)
    return views


def files_for(entry: Entry, view: View) -> list[Path]:
    return {
        "both": [entry.stt, entry.srt],
        "original": [entry.stt],
        "translated": [entry.srt],
        "srt": [entry.srt],
        "txt": [entry.txt],
        "docx": [entry.docx],
    }[view.key]


def clock(seconds: float) -> str:
    seconds = int(max(seconds, 0))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def pair(original: list[Cue], translated: list[Cue]) -> list[tuple[Cue, Cue | None]]:
    """Ghép từng câu gốc với câu dịch. Cùng số khối thì ghép theo thứ tự, không
    thì theo mốc bắt đầu (file sửa tay có thể thêm bớt khối)."""
    if len(original) == len(translated):
        return list(zip(original, translated))
    by_start = {round(cue.start, 1): cue for cue in translated}
    return [(cue, by_start.get(round(cue.start, 1))) for cue in original]


def cue_rows(original: list[Cue] | None, translated: list[Cue] | None,
             view: str) -> list[tuple[str, str, str]]:
    """Các dòng hiển thị: (mốc giờ, chữ chính, chữ phụ in nhạt phía trên)."""
    if view == "both" and original is not None and translated is not None:
        return [(clock(o.start), t.text if t else "(chưa có câu dịch)", o.text)
                for o, t in pair(original, translated)]
    cues = original if view == "original" else translated
    return [(clock(cue.start), cue.text, "") for cue in cues or []]


def read_cues(path: Path) -> list[Cue]:
    return parse_srt(path.read_text(encoding="utf-8-sig", errors="replace"))


def read_paragraphs(path: Path) -> list[str]:
    if path.suffix.lower() == ".docx":
        from docx import Document
        return [p.text.strip() for p in Document(str(path)).paragraphs if p.text.strip()]
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    blocks = [" ".join(block.split()) for block in text.replace("\r\n", "\n").split("\n\n")]
    return [block for block in blocks if block]


class Preview(ttk.Frame):
    """Tiêu đề, thanh chuyển cách xem, và vùng chữ chỉ đọc có thanh cuộn."""

    def __init__(self, master, fonts: dict) -> None:
        super().__init__(master, style="OnCard.TFrame")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.entry: Entry | None = None
        self.mode = "srt"
        self.views: list[View] = []
        self.chosen: dict[str, str] = {}   # cách xem người dùng chọn, nhớ riêng từng chế độ
        self.shown: tuple | None = None    # (khoá, cách xem, thời điểm sửa file) đang hiện

        head = ttk.Frame(self, style="OnCard.TFrame")
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)
        ttk.Label(head, text="Xem trước", style="CardTitle.TLabel").grid(
            row=0, column=0, sticky="w")
        # Dòng riêng: cột phải hẹp, chung dòng thì tiêu đề bị cắt.
        self.segments = ttk.Frame(head, style="OnCard.TFrame")
        self.segments.grid(row=1, column=0, sticky="w")

        self.var_caption = tk.StringVar()
        self.caption = ttk.Label(self, textvariable=self.var_caption, style="CardHint.TLabel",
                                 justify="left", anchor="w")
        self.caption.grid(row=1, column=0, sticky="ew", pady=(2, 6))
        self.caption.bind("<Configure>", lambda e: self.caption.configure(
            wraplength=max(e.width - 4, 80)))

        box = ttk.Frame(self, style="OnCard.TFrame")
        box.grid(row=2, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        ui = fonts["ui"]
        self.text = tk.Text(box, wrap="word", relief="flat", borderwidth=0,
                            highlightthickness=0, background=theme.PANEL,
                            foreground=theme.INK, font=(ui, theme.SIZE_BODY),
                            padx=0, pady=2, cursor="arrow", height=6, width=10,
                            selectbackground=theme.SELECT, selectforeground=theme.INK,
                            inactiveselectbackground=theme.SELECT)
        self.text.grid(row=0, column=0, sticky="nsew")
        bar = ttk.Scrollbar(box, orient="vertical", command=self.text.yview)
        bar.grid(row=0, column=1, sticky="ns", padx=(4, 0))
        self.text.configure(yscrollcommand=bar.set)
        self.text.tag_configure("time", foreground=theme.FAINT, font=(ui, theme.SIZE_HINT),
                                spacing1=8)
        self.text.tag_configure("sub", foreground=theme.FAINT, font=(ui, theme.SIZE_HINT))
        self.text.tag_configure("main", foreground=theme.INK, spacing3=2)
        self.text.tag_configure("para", foreground=theme.INK, spacing3=10)
        self.text.tag_configure("empty", foreground=theme.FAINT, spacing1=6)
        # Chỉ đọc nhưng vẫn bôi đen, chép được.
        self.text.bind("<Key>", self._readonly)
        self.clear()

    @staticmethod
    def _readonly(event) -> str | None:
        ctrl = event.state & 0x4
        if ctrl and event.keysym.lower() in ("c", "a"):
            if event.keysym.lower() == "a":
                event.widget.tag_add("sel", "1.0", "end")
                return "break"
            return None
        if event.keysym in ("Up", "Down", "Prior", "Next", "Home", "End"):
            return None
        return "break"

    # ----- hiển thị -------------------------------------------------------

    def clear(self, message: str = "", mode: str | None = None) -> None:
        self.entry, self.views, self.shown = None, [], None
        self.mode = mode or self.mode
        self._segments([])
        what = "phụ đề" if self.mode == "srt" else "bản chép lời"
        self.var_caption.set("")
        self._write_message(message or f"Chọn một dòng trong bảng để xem {what}.")

    def show(self, entry: Entry, mode: str, hint: str = "") -> None:
        """Hiện file của một dòng. Gọi lại khi file vừa đổi thì vẽ lại, không thì thôi."""
        self.mode = mode
        views = views_for(entry, mode)
        if not views:
            self.entry, self.views, self.shown = entry, [], None
            self._segments([])
            self.var_caption.set(entry.video.name)
            what = "phụ đề" if mode == "srt" else "bản chép lời"
            self._write_message(f"Chưa có {what}.")
            return
        key = self.chosen.get(mode)
        view = next((v for v in views if v.key == key), views[0])
        stamp = self._stamp(entry, view)
        if self.shown == (str(entry.video), view.key, stamp):
            return
        keep_scroll = self.shown is not None and self.shown[0] == str(entry.video)
        top = self.text.yview()[0] if keep_scroll else 0.0
        self.entry, self.views = entry, views
        self._segments(views if len(views) > 1 else [], view)
        names = " + ".join(p.name for p in files_for(entry, view))
        self.var_caption.set(names + (f"\n{hint}" if hint else ""))
        try:
            self._render(entry, view)
        except Exception as exc:        # file đang ghi dở, hỏng, bị khoá...
            self._write_message(f"Không đọc được: {exc}")
            self.shown = None
            return
        self.shown = (str(entry.video), view.key, stamp)
        self.text.yview_moveto(top)

    def _stamp(self, entry: Entry, view: View) -> tuple:
        stamp = []
        for path in files_for(entry, view):
            try:
                info = path.stat()
                stamp.append((info.st_mtime_ns, info.st_size))
            except OSError:
                stamp.append(None)
        return tuple(stamp)

    def _choose(self, key: str) -> None:
        self.chosen[self.mode] = key
        if self.entry is not None:
            self.shown = None
            hint = self.var_caption.get().partition("\n")[2]
            self.show(self.entry, self.mode, hint)

    def _segments(self, views: list[View], current: View | None = None) -> None:
        for child in self.segments.winfo_children():
            child.destroy()
        for index, view in enumerate(views):
            style = "QuietOn.TButton" if view == current else "Quiet.TButton"
            # Bề rộng theo chữ: mặc định ttk ép nút rộng tối thiểu 11 ký tự.
            ttk.Button(self.segments, text=view.label, style=style,
                       width=len(view.label) + 1,
                       command=lambda k=view.key: self._choose(k)).grid(
                row=0, column=index, padx=(4 if index else 0, 0), pady=(6, 0))

    def _render(self, entry: Entry, view: View) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        if view.key in ("txt", "docx"):
            path = entry.txt if view.key == "txt" else entry.docx
            for paragraph in read_paragraphs(path):
                self.text.insert("end", paragraph + "\n", "para")
        else:
            original = read_cues(entry.stt) if view.key in ("both", "original") else None
            translated = read_cues(entry.srt) if view.key in ("both", "translated",
                                                               "srt") else None
            rows = cue_rows(original, translated,
                            "translated" if view.key == "srt" else view.key)
            for when, main, sub in rows:
                self.text.insert("end", when + "\n", "time")
                if sub:
                    self.text.insert("end", sub + "\n", "sub")
                self.text.insert("end", main + "\n", "main")
            if not rows:
                self.text.insert("end", "File không có khối phụ đề nào.\n", "empty")
        self.text.delete("end-1c", "end")

    def _write_message(self, message: str) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("end", message, "empty")
