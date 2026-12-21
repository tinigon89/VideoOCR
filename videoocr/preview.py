"""Khung Xem trước: phát video kèm phụ đề, và danh sách câu để soát.

Chế độ Phụ đề có bản gốc (.stt) và bản dịch (.srt). Bản dịch giữ nguyên số khối
và mốc thời gian của bản gốc, nên ghép được từng câu. Bấm một câu thì video tua
tới câu đó; câu đang nói được tô sáng. Chế độ Văn bản xem bản chép lời (.txt)
hoặc bản đã biên tập (.docx), video vẫn phát được nhưng không có phụ đề.

Cùng một khung dùng cho cột phải (dọc, video nhỏ) và cửa sổ Mở to (ngang).
"""

from __future__ import annotations

import atexit
import bisect
import itertools
import shutil
import tempfile
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import ttk

from . import theme
from .speakers import preview_labels
from .player import VideoPane, clock
from .scanner import Entry, has_subtitle
from .subtitle import Cue, parse_srt, render_srt

__all__ = ["Preview", "Viewer", "views_for", "files_for", "clock", "pair", "cue_rows",
           "read_cues", "read_paragraphs", "combined_cues"]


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


def pair(original: list[Cue], translated: list[Cue]) -> list[tuple[Cue, Cue | None]]:
    """Ghép từng câu gốc với câu dịch. Cùng số khối thì ghép theo thứ tự, không
    thì theo mốc bắt đầu (file sửa tay có thể thêm bớt khối)."""
    if len(original) == len(translated):
        return list(zip(original, translated))
    by_start = {round(cue.start, 1): cue for cue in translated}
    return [(cue, by_start.get(round(cue.start, 1))) for cue in original]


def cue_rows(original: list[Cue] | None, translated: list[Cue] | None,
             view: str, labels: list[str | None] | None = None) -> list[tuple[str, str, str]]:
    """Các dòng hiển thị: (mốc giờ, chữ chính, chữ phụ in nhạt phía trên).

    ``labels`` (nếu có) là nhãn người nói của từng dòng, ghép sau mốc giờ.
    """
    if view == "both" and original is not None and translated is not None:
        rows = [(clock(o.start), t.text if t else "(chưa có câu dịch)", o.text)
                for o, t in pair(original, translated)]
    else:
        cues = original if view == "original" else translated
        rows = [(clock(cue.start), cue.text, "") for cue in cues or []]
    if labels:
        rows = [(f"{when} · {labels[i]}" if i < len(labels) and labels[i] else when, main, sub)
                for i, (when, main, sub) in enumerate(rows)]
    return rows


def combined_cues(original: list[Cue], translated: list[Cue]) -> list[Cue]:
    """Phụ đề hiện trên video ở cách xem Cả hai: câu gốc ngay trên câu dịch."""
    return [Cue(o.start, o.end, f"{o.text}\n{t.text}" if t else o.text)
            for o, t in pair(original, translated)]


def read_cues(path: Path) -> list[Cue]:
    return parse_srt(path.read_text(encoding="utf-8-sig", errors="replace"))


def read_paragraphs(path: Path) -> list[str]:
    if path.suffix.lower() == ".docx":
        from docx import Document
        return [p.text.strip() for p in Document(str(path)).paragraphs if p.text.strip()]
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    blocks = [" ".join(block.split()) for block in text.replace("\r\n", "\n").split("\n\n")]
    return [block for block in blocks if block]


_scratch: Path | None = None
_counter = itertools.count()


def scratch_file(suffix: str) -> Path:
    """File tạm cho phụ đề ghép; cả thư mục bị xoá khi thoát app."""
    global _scratch
    if _scratch is None:
        _scratch = Path(tempfile.mkdtemp(prefix="videoocr_xem_"))
        atexit.register(shutil.rmtree, _scratch, True)
    return _scratch / f"{next(_counter)}{suffix}"


class Viewer(ttk.Frame):
    """Thanh chuyển cách xem, video, và danh sách câu chỉ đọc."""

    def __init__(self, master, fonts: dict, *, wide: bool = False, title: str = "Xem trước",
                 chosen: dict | None = None, on_expand=None, volume: int = 80,
                 muted: bool = False, on_volume=None) -> None:
        super().__init__(master, style="OnCard.TFrame")
        self.wide = wide
        self.entry: Entry | None = None
        self.mode = "srt"
        self.views: list[View] = []
        self.hint = ""
        # Cách xem người dùng chọn, nhớ riêng từng chế độ; cửa sổ Mở to dùng chung.
        self.chosen: dict[str, str] = chosen if chosen is not None else {}
        self.shown: tuple | None = None    # (video, cách xem, dấu thời gian file) đang hiện
        self.spans: list[tuple[float, float]] = []   # mốc từng câu trong danh sách
        self.starts: list[float] = []
        self.current: int | None = None
        self.suspended = False             # cửa sổ Mở to đang phát thay

        if wide:
            self.columnconfigure(0, weight=1)
            self.columnconfigure(1, minsize=340)
            self.rowconfigure(0, weight=1)
            side = ttk.Frame(self, style="OnCard.TFrame", padding=(14, 0, 0, 0))
            side.grid(row=0, column=1, sticky="nsew")
            side.columnconfigure(0, weight=1)
            side.rowconfigure(3, weight=1)
            self.pane = VideoPane(self, fonts, fill=True, sub_scale=1.0,
                                  on_time=self._on_time, volume=volume, muted=muted,
                                  on_volume=on_volume)
            self.pane.grid(row=0, column=0, sticky="nsew")
            host = side
        else:
            self.columnconfigure(0, weight=1)
            self.rowconfigure(4, weight=1)
            host = self
            self.pane = VideoPane(self, fonts, fill=False, max_height=230, sub_scale=1.6,
                                  on_time=self._on_time, on_expand=on_expand,
                                  volume=volume, muted=muted, on_volume=on_volume)

        head = ttk.Frame(host, style="OnCard.TFrame")
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(0, weight=1)
        if title:
            ttk.Label(head, text=title, style="CardTitle.TLabel").grid(
                row=0, column=0, sticky="w")
        # Dòng riêng: cột phải hẹp, chung dòng thì tiêu đề bị cắt.
        self.segments = ttk.Frame(head, style="OnCard.TFrame")
        self.segments.grid(row=1, column=0, sticky="w")

        self.var_caption = tk.StringVar()
        self.caption = ttk.Label(host, textvariable=self.var_caption, style="CardHint.TLabel",
                                 justify="left", anchor="w")
        self.caption.grid(row=1, column=0, sticky="ew", pady=(2, 6))
        self.caption.bind("<Configure>", lambda e: self.caption.configure(
            wraplength=max(e.width - 4, 80)))

        if not wide:
            self.pane.grid(row=2, column=0, sticky="ew", pady=(0, 8))
            self.bind("<Configure>", self._on_resize)

        box = ttk.Frame(host, style="OnCard.TFrame")
        box.grid(row=3 if wide else 4, column=0, sticky="nsew")
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)
        ui = fonts["ui"]
        self.text = tk.Text(box, wrap="word", relief="flat", borderwidth=0,
                            highlightthickness=0, background=theme.PANEL,
                            foreground=theme.INK, font=(ui, theme.SIZE_BODY),
                            padx=4, pady=2, cursor="arrow", height=4, width=10,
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
        self.text.tag_configure("now", background=theme.ACCENT_SOFT)
        self.text.tag_raise("sel")
        # Chỉ đọc nhưng vẫn bôi đen, chép được; bấm vào câu thì tua video.
        self.text.bind("<Key>", self._readonly)
        self.text.bind("<ButtonRelease-1>", self._on_click)
        self.clear()

    def _readonly(self, event) -> str | None:
        if event.keysym == "space":
            self.pane.toggle()          # phím cách: phát / dừng, như mọi trình phát
            return "break"
        if event.keysym.lower() == "m" and not event.state & 0x4:
            self.pane.toggle_mute()     # m: tắt / bật tiếng
            return "break"
        ctrl = event.state & 0x4
        if ctrl and event.keysym.lower() in ("c", "a"):
            if event.keysym.lower() == "a":
                event.widget.tag_add("sel", "1.0", "end")
                return "break"
            return None
        if event.keysym in ("Up", "Down", "Prior", "Next", "Home", "End"):
            return None
        return "break"

    def _on_resize(self, event) -> None:
        # Màn hình video lấy tối đa nửa chiều cao khung, và luôn chừa chừng 110 px
        # cho danh sách câu (tiêu đề, nút chuyển, hàng nút video chiếm khoảng 110 px).
        if not self.wide:
            self.pane.limit_height(min(int(event.height * 0.5), event.height - 220))

    # ----- hiển thị -------------------------------------------------------

    def busy(self) -> bool:
        """Đang phát video: đừng tự nhảy sang file khác."""
        return self.pane.playing()

    def clear(self, message: str = "", mode: str | None = None) -> None:
        self.entry, self.views, self.shown = None, [], None
        self.mode = mode or self.mode
        self._segments([])
        what = "video" if self.mode == "srt" else "bản chép lời"
        self.var_caption.set("")
        self._list_cues([])
        self._write_message(message or f"Chọn một dòng trong bảng để xem {what}.")
        self.pane.unload()
        if not self.wide:
            self.pane.grid_remove()

    def show(self, entry: Entry, mode: str, hint: str = "", *, auto: bool = False,
             start: float | None = None, play: bool | None = None) -> None:
        """Hiện một dòng. Gọi lại khi file vừa đổi thì vẽ lại, không thì thôi.

        auto: do app tự gọi khi một file vừa xong; đang phát video khác thì bỏ qua.
        """
        if auto and self.entry is not None and self.entry.video != entry.video and self.busy():
            return
        self.mode, self.hint = mode, hint
        is_video = entry.kind == "video"
        if not self.wide:
            if is_video:
                self.pane.grid()
            else:
                self.pane.grid_remove()
        views = views_for(entry, mode)
        key = self.chosen.get(mode)
        view = next((v for v in views if v.key == key), views[0]) if views else None
        stamp = (str(entry.video), view.key if view else None, self._stamp(entry, view))
        if self.shown == stamp and start is None:
            return
        keep_scroll = self.shown is not None and self.shown[0] == str(entry.video)
        top = self.text.yview()[0] if keep_scroll else 0.0
        self.entry, self.views = entry, views
        self._segments(views if len(views) > 1 else [], view)

        sub = None
        if view is None:
            self.var_caption.set(entry.video.name)
            what = "phụ đề" if mode == "srt" else "bản chép lời"
            self._list_cues([])
            self._write_message(f"Chưa có {what}.")
        else:
            names = " + ".join(p.name for p in files_for(entry, view))
            self.var_caption.set(names + (f"\n{hint}" if hint else ""))
            try:
                sub = self._render(entry, view)
            except Exception as exc:        # file đang ghi dở, hỏng, bị khoá...
                self._list_cues([])
                self._write_message(f"Không đọc được: {exc}")
                stamp = None
        self.shown = stamp
        self.text.yview_moveto(top)
        if is_video and not self.suspended:
            self.pane.load(entry.video, sub, start=start, play=play)
        elif not is_video:
            self.pane.unload()

    def _stamp(self, entry: Entry, view: View | None) -> tuple:
        stamp = []
        for path in files_for(entry, view) if view else []:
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
            self.show(self.entry, self.mode, self.hint)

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

    def _render(self, entry: Entry, view: View) -> Path | None:
        """Đổ chữ vào danh sách. Trả về file phụ đề để hiện trên video."""
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        sub: Path | None = None
        spans: list[tuple[float, float]] = []
        if view.key in ("txt", "docx"):
            path = entry.txt if view.key == "txt" else entry.docx
            for paragraph in read_paragraphs(path):
                self.text.insert("end", paragraph + "\n", "para")
        else:
            original = read_cues(entry.stt) if view.key in ("both", "original") else None
            translated = read_cues(entry.srt) if view.key in ("both", "translated",
                                                               "srt") else None
            timeline = original if original is not None else translated or []
            rows = cue_rows(original, translated,
                            "translated" if view.key == "srt" else view.key,
                            preview_labels(entry.video, timeline))
            for index, (when, main, sub_text) in enumerate(rows):
                tag = f"c{index}"
                self.text.insert("end", when + "\n", ("time", tag))
                if sub_text:
                    self.text.insert("end", sub_text + "\n", ("sub", tag))
                self.text.insert("end", main + "\n", ("main", tag))
                spans.append((timeline[index].start, timeline[index].end))
            if not rows:
                self.text.insert("end", "File không có khối phụ đề nào.\n", "empty")
            if view.key == "both":
                sub = scratch_file(".srt")
                sub.write_text(render_srt(combined_cues(original, translated)),
                               encoding="utf-8")
            else:
                sub = files_for(entry, view)[0]
        self.text.delete("end-1c", "end")
        self._list_cues(spans)
        return sub

    def _list_cues(self, spans: list[tuple[float, float]]) -> None:
        self.spans = spans
        self.starts = [start for start, _ in spans]
        self.current = None
        self.text.tag_remove("now", "1.0", "end")

    def _write_message(self, message: str) -> None:
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("end", message, "empty")

    # ----- đồng bộ với video ---------------------------------------------

    def cue_at(self, seconds: float) -> int | None:
        index = bisect.bisect_right(self.starts, seconds) - 1
        if index < 0:
            return None
        _start, end = self.spans[index]
        return index if seconds < end + 0.25 else None

    def _on_time(self, seconds: float) -> None:
        index = self.cue_at(seconds)
        if index == self.current:
            return
        self.text.tag_remove("now", "1.0", "end")
        self.current = index
        if index is None:
            return
        ranges = self.text.tag_ranges(f"c{index}")
        if ranges:
            self.text.tag_add("now", ranges[0], ranges[-1])
            if self.pane.playing():
                self.text.see(ranges[-1])
                self.text.see(ranges[0])

    def _on_click(self, event) -> None:
        if self.text.tag_ranges("sel"):
            return                      # đang bôi đen để chép, đừng tua
        index = self.text.index(f"@{event.x},{event.y}")
        for tag in self.text.tag_names(index):
            if tag.startswith("c") and tag[1:].isdigit():
                position = int(tag[1:])
                if position < len(self.starts):
                    self.pane.seek(self.starts[position])
                    self._on_time(self.starts[position] + 0.01)
                return


class Preview(Viewer):
    """Khung ở cột phải, có nút Mở to sang cửa sổ riêng co giãn được."""

    def __init__(self, master, fonts: dict, volume: int = 80, muted: bool = False) -> None:
        self.fonts = fonts
        self.big: Viewer | None = None
        self.big_window: tk.Toplevel | None = None
        # Âm lượng dùng chung cho khung nhỏ và cửa sổ Mở to; app lưu vào cấu hình.
        self.volume, self.muted = volume, muted
        super().__init__(master, fonts, wide=False, on_expand=self.expand,
                         volume=volume, muted=muted, on_volume=self._volume_changed)

    def set_volume(self, volume: int, muted: bool) -> None:
        self.volume, self.muted = volume, muted
        self.pane.set_volume(volume, muted)
        if self.big is not None:
            self.big.pane.set_volume(volume, muted)

    def _volume_changed(self, volume: int, muted: bool) -> None:
        self.volume, self.muted = volume, muted
        for viewer in (self, self.big):
            if viewer is not None and (viewer.pane.volume, viewer.pane.muted) != (volume, muted):
                viewer.pane.set_volume(volume, muted)

    def busy(self) -> bool:
        return super().busy() or (self.big is not None and self.big.busy())

    def show(self, entry: Entry, mode: str, hint: str = "", **kwargs) -> None:
        if kwargs.get("auto") and self.busy() and (
                self.entry is None or self.entry.video != entry.video):
            return
        super().show(entry, mode, hint, **kwargs)
        if self.big is not None:
            kwargs.pop("auto", None)
            self.big.show(entry, mode, hint, **kwargs)

    def clear(self, message: str = "", mode: str | None = None) -> None:
        super().clear(message, mode)
        if getattr(self, "big", None) is not None:
            self.big.clear(message, mode)

    def _choose(self, key: str) -> None:
        super()._choose(key)
        if self.big is not None and self.entry is not None:
            self.big.shown = None
            self.big.show(self.entry, self.mode, self.hint)

    def expand(self) -> None:
        if self.big_window is not None:
            self.big_window.lift()
            return
        if self.entry is None or self.entry.kind != "video":
            return
        at, was_playing = self.pane.position(), self.pane.playing()
        self.pane.pause()
        self.suspended = True
        window = tk.Toplevel(self, background=theme.SURFACE)
        window.title(f"Xem video - {self.entry.video.name}")
        width = min(1280, self.winfo_screenwidth() - 160)
        height = min(760, self.winfo_screenheight() - 160)
        window.geometry(f"{width}x{height}")
        window.minsize(720, 420)
        card = ttk.Frame(window, style="Card.TFrame", padding=(16, 14, 16, 16))
        card.pack(fill="both", expand=True, padx=12, pady=12)
        self.big = Viewer(card, self.fonts, wide=True, title="", chosen=self.chosen,
                          volume=self.volume, muted=self.muted,
                          on_volume=self._volume_changed)
        self.big.pack(fill="both", expand=True)
        self.big_window = window
        window.protocol("WM_DELETE_WINDOW", self.collapse)
        window.bind("<Escape>", lambda _e: self.collapse())
        window.bind("<space>", lambda e: None if e.widget is self.big.text
                    else self.big.pane.toggle())
        window.bind("<KeyPress-m>", lambda e: None if e.widget is self.big.text
                    else self.big.pane.toggle_mute())
        window.update_idletasks()
        self.big.show(self.entry, self.mode, self.hint, start=at, play=was_playing)

    def collapse(self) -> None:
        if self.big_window is None:
            return
        at = self.big.pane.position() if self.big is not None else 0.0
        window, self.big_window, self.big = self.big_window, None, None
        window.destroy()
        self.suspended = False
        if self.entry is not None and self.entry.kind == "video":
            self.shown = None
            self.show(self.entry, self.mode, self.hint, start=at)

    def destroy(self) -> None:
        if self.big_window is not None:
            window, self.big_window, self.big = self.big_window, None, None
            window.destroy()
        super().destroy()
