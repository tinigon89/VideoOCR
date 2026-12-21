"""Bảng màu, font và kiểu widget cho giao diện.

Hướng thiết kế: một bàn làm việc yên tĩnh cho việc chạy hàng giờ. Thanh bên
màu mực xanh đậm giữ phần điều hướng và **quy trình** của chế độ đang chọn -
đó là chỗ duy nhất được phép nổi bật, vì nó trả lời câu hỏi người dùng hỏi
nhiều nhất: "đang làm tới bước nào?". Phần còn lại là nền xám khoáng nhạt với
các thẻ trắng, một màu hành động duy nhất là xanh mòng két đậm.

Hai quyết định kỹ thuật giữ từ bản trước:

* Dùng theme ``clam`` làm nền thay vì ``vista``. Theme gốc của Windows bỏ qua
  gần hết thuộc tính màu mà ttk khai báo, và không cho thay phần tử bằng ảnh.
* **Màu trạng thái tách khỏi màu hành động.** Chấm trạng thái dùng bộ màu cố
  định đã kiểm mù màu; "đang chạy" là xanh dương để không lẫn với nút xanh
  mòng két và với xanh lá "đã xong".
"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

from . import rounded

# --- màu -----------------------------------------------------------------
# Tỉ lệ tương phản WCAG đo bằng máy, ghi ngay cạnh từng cặp màu dùng cho chữ.

INK = "#14201E"        # chữ chính                 16,7:1 trên trắng
SECONDARY = "#3E4D4A"  # nhãn ô nhập                7,9:1 trên nền
MUTED = SECONDARY
FAINT = "#566562"      # chú thích                 5,5:1 trên nền
LINE = "#CFD9D6"
HAIRLINE = "#E1E8E6"
SURFACE = "#EFF3F2"    # nền cửa sổ
PANEL = "#FFFFFF"      # thẻ nội dung
ZEBRA = "#F6F8F8"
SELECT = "#D6EBE6"

# Thanh bên.
SIDEBAR = "#16302C"
SIDEBAR_HOVER = "#1E3D38"
SIDEBAR_ACTIVE = "#254A44"
SIDEBAR_TEXT = "#E8F1EE"     # 12,2:1 trên nền thanh bên
SIDEBAR_MUTED = "#A3BCB6"    # 7,0:1
SIDEBAR_FAINT = "#7F9993"    # 4,6:1 - chỉ dùng cho bước đã tắt, luôn kèm chữ "tắt"
SIDEBAR_GLOW = "#6FD3C1"     # vạch chọn và bước đang chạy, 7,9:1

# Màu hành động.
ACCENT = "#0E6A5F"           # chữ trắng trên nền này 6,5:1
ACCENT_DEEP = "#0A5249"
ACCENT_SOFT = "#E2F1EE"
ACCENT_TRACK = "#CDE4DF"     # rãnh vòng tiến độ: bậc nhạt của chính màu chạy

# Màu trạng thái: bộ cố định đã kiểm mù màu đỏ-lục, luôn đi kèm nhãn chữ.
GOOD = "#0CA30C"
WARNING = "#FAB219"
CRITICAL = "#D03B3B"
RUNNING = "#2F6FDB"
NEUTRAL = "#C3CCCA"

STATUS_DOTS = {
    "todo": NEUTRAL,
    "wait": WARNING,
    "running": RUNNING,
    "have": GOOD,
    "error": CRITICAL,
}
ROW_TINTS = {
    "running": "#E8F0FC",
    "error": "#FCEEEE",
}

WARN_TEXT = "#8A5A00"
LOG_COLORS = {
    "info": INK,
    "warn": WARN_TEXT,
    "error": "#B42318",
    "success": "#006300",
}

# --- hình khối ------------------------------------------------------------
R_BUTTON = 8
R_FIELD = 8
R_CARD = 12
BAR_THICKNESS = 8

# --- font -----------------------------------------------------------------
# Bahnschrift (họ DIN của Windows) cho tiêu đề và con số lớn: gọn, có tính kỹ
# thuật, đủ dấu tiếng Việt. Segoe UI Variable cho chữ thường. Chữ đơn cách chỉ
# dùng ở nhật ký, nơi canh cột thật sự có ích.
DISPLAY = "Bahnschrift SemiBold"
UI = "Segoe UI Variable Text"
UI_FALLBACK = "Segoe UI"
MONO = "Cascadia Mono"

SIZE_HINT = 9
SIZE_BODY = 10
SIZE_TITLE = 11
SIZE_STATUS = 12
SIZE_PAGE_TITLE = 19
HERO_PX = 46


def pick_font(preferred: str, fallback: str) -> str:
    try:
        return preferred if preferred in set(tkfont.families()) else fallback
    except tk.TclError:  # pragma: no cover - chỉ xảy ra khi chưa có Tk
        return fallback


def apply(root: tk.Misc) -> dict[str, str]:
    """Dựng toàn bộ kiểu widget. Trả về tên font thật sự dùng được."""
    ui = pick_font(UI, pick_font(UI_FALLBACK, "Arial"))
    display = pick_font(DISPLAY, pick_font("Segoe UI Semibold", ui))
    mono = pick_font(MONO, "Consolas")
    fonts = {"ui": ui, "display": display, "mono": mono, "semibold": display}

    rounded.forget_images()
    style = ttk.Style(root)
    style.theme_use("clam")
    root.configure(background=SURFACE)

    style.configure(".", background=SURFACE, foreground=INK,
                    font=(ui, SIZE_BODY), borderwidth=0, focuscolor=SURFACE)
    style.configure("TFrame", background=SURFACE)
    style.configure("TLabel", background=SURFACE, foreground=INK)
    style.configure("Muted.TLabel", foreground=SECONDARY)
    style.configure("Hint.TLabel", foreground=FAINT, font=(ui, SIZE_HINT))
    style.configure("Warn.TLabel", foreground=WARN_TEXT, font=(ui, SIZE_HINT))

    style.configure("PageTitle.TLabel", foreground=INK, font=(display, SIZE_PAGE_TITLE))
    style.configure("PageLead.TLabel", foreground=FAINT, font=(ui, SIZE_BODY))

    # Nhãn nằm trên thẻ trắng phải đổi nền theo.
    style.configure("OnCard.TFrame", background=PANEL)
    style.configure("OnCard.TLabel", background=PANEL, foreground=INK)
    style.configure("CardTitle.TLabel", background=PANEL, foreground=INK,
                    font=(display, SIZE_STATUS))
    style.configure("CardMuted.TLabel", background=PANEL, foreground=SECONDARY)
    style.configure("CardHint.TLabel", background=PANEL, foreground=FAINT,
                    font=(ui, SIZE_HINT))
    style.configure("CardWarn.TLabel", background=PANEL, foreground=WARN_TEXT,
                    font=(ui, SIZE_HINT))

    # Thẻ Tiến độ.
    style.configure("TileLabel.TLabel", background=PANEL, foreground=FAINT,
                    font=(ui, SIZE_HINT))
    style.configure("TileValue.TLabel", background=PANEL, foreground=INK,
                    font=(display, SIZE_STATUS))
    style.configure("FileName.TLabel", background=PANEL, foreground=INK,
                    font=(ui, SIZE_BODY))
    style.configure("Stage.TLabel", background=PANEL, foreground=SECONDARY,
                    font=(ui, SIZE_HINT))

    style.configure("EmptyTitle.TLabel", background=PANEL, foreground=INK,
                    font=(display, SIZE_STATUS))
    style.configure("EmptyHint.TLabel", background=PANEL, foreground=FAINT,
                    font=(ui, SIZE_BODY))

    _buttons(style, ui)
    _fields(style)
    _checks(style)

    style.configure("TSeparator", background=HAIRLINE)
    style.configure("TPanedwindow", background=SURFACE)
    style.configure("Sash", sashthickness=10, gripcount=0)

    rounded.bar_style(style, "CardPill.Horizontal.TProgressbar", BAR_THICKNESS,
                      PANEL, ACCENT_TRACK, ACCENT)
    rounded.card_style(style, "Card.TFrame", R_CARD, SURFACE, PANEL, HAIRLINE)

    style.configure("Cue.Treeview", background=PANEL, fieldbackground=PANEL,
                    foreground=INK, rowheight=30, borderwidth=0, relief="flat",
                    bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL,
                    font=(ui, SIZE_BODY))
    style.map("Cue.Treeview",
              background=[("selected", SELECT)], foreground=[("selected", INK)])
    style.configure("Cue.Treeview.Heading", background=PANEL, foreground=SECONDARY,
                    relief="flat", borderwidth=0, padding=(10, 9),
                    font=(ui, SIZE_HINT, "bold"))
    style.map("Cue.Treeview.Heading", background=[("active", ZEBRA)])

    style.configure("Vertical.TScrollbar", background=LINE, troughcolor=PANEL,
                    bordercolor=PANEL, arrowcolor=SECONDARY, gripcount=0,
                    arrowsize=12, width=11)
    style.map("Vertical.TScrollbar", background=[("active", FAINT)])

    return fonts


def _buttons(style: ttk.Style, ui: str) -> None:
    # Tất cả kiểu bo góc mang tên riêng. Đừng thay layout của kiểu gốc
    # (TButton, TEntry, TCombobox, TCheckbutton): ttk còn dùng chúng cho
    # bộ phận bên trong Treeview, Combobox và PanedWindow.
    for name, background in (("Rounded.TButton", SURFACE), ("CardRounded.TButton", PANEL)):
        rounded.button_style(
            style, name, R_BUTTON, background,
            {
                "": (PANEL, LINE),
                "active": (ACCENT_SOFT, ACCENT),
                "pressed": (LINE, LINE),
                "disabled": (background, HAIRLINE),
            },
            padding=(13, 7),
        )
        style.configure(name, foreground=INK, font=(ui, SIZE_BODY), anchor="center")
        style.map(name, foreground=[("disabled", FAINT)])

    rounded.button_style(
        style, "CardAccent.TButton", R_BUTTON, PANEL,
        {
            "": (ACCENT, ACCENT),
            "active": (ACCENT_DEEP, ACCENT_DEEP),
            "pressed": (ACCENT_DEEP, ACCENT_DEEP),
            "disabled": ("#B5D3CD", "#B5D3CD"),
        },
        padding=(24, 11),
    )
    style.configure("CardAccent.TButton", foreground="#FFFFFF", anchor="center",
                    font=(ui, SIZE_TITLE, "bold"))
    style.map("CardAccent.TButton", foreground=[("disabled", "#FFFFFF")])

    # Nút phụ trên thẻ: chữ xanh, không khung.
    rounded.button_style(
        style, "Quiet.TButton", R_BUTTON, PANEL,
        {
            "": (PANEL, None),
            "active": (ACCENT_SOFT, None),
            "pressed": (LINE, None),
            "disabled": (PANEL, None),
        },
        padding=(10, 5),
    )
    style.configure("Quiet.TButton", foreground=ACCENT, font=(ui, SIZE_HINT),
                    anchor="center")
    style.map("Quiet.TButton", foreground=[("disabled", FAINT)])

    # Nút đang chọn của thanh chuyển (Xem trước: Cả hai / Gốc / Dịch).
    rounded.button_style(
        style, "QuietOn.TButton", R_BUTTON, PANEL,
        {
            "": (ACCENT_SOFT, None),
            "active": (ACCENT_SOFT, None),
            "pressed": (LINE, None),
            "disabled": (ACCENT_SOFT, None),
        },
        padding=(10, 5),
    )
    style.configure("QuietOn.TButton", foreground=ACCENT_DEEP,
                    font=(ui, SIZE_HINT, "bold"), anchor="center")

    # Thanh tua video ở khung Xem trước.
    style.configure("Seek.Horizontal.TScale", background=ACCENT, troughcolor=ACCENT_TRACK,
                    bordercolor=PANEL, lightcolor=ACCENT, darkcolor=ACCENT_DEEP,
                    sliderlength=14, sliderthickness=12, troughrelief="flat",
                    gripcount=0)
    style.map("Seek.Horizontal.TScale", background=[("active", ACCENT_DEEP)])


def _fields(style: ttk.Style) -> None:
    for prefix, background in (("Rounded", SURFACE), ("Card", PANEL)):
        rounded.field_style(style, f"{prefix}.TEntry", R_FIELD, background, PANEL,
                            LINE, ACCENT, padding=(10, 7))
        style.configure(f"{prefix}.TEntry", foreground=INK, insertcolor=INK,
                        selectbackground=SELECT, selectforeground=INK)

        rounded.field_style(style, f"{prefix}.TCombobox", R_FIELD, background, PANEL,
                            LINE, ACCENT, padding=(10, 6), arrow=True)
        # Ô mũi tên của clam có nền và viền riêng; tô trùng màu ô cho liền một khối.
        style.configure(f"{prefix}.TCombobox", foreground=INK, arrowcolor=SECONDARY,
                        selectbackground=PANEL, selectforeground=INK,
                        background=PANEL, bordercolor=PANEL, lightcolor=PANEL,
                        darkcolor=PANEL, arrowsize=13)
        style.map(f"{prefix}.TCombobox", foreground=[("disabled", FAINT)],
                  fieldbackground=[("readonly", PANEL)],
                  background=[("active", PANEL), ("pressed", PANEL), ("readonly", PANEL)])

    style.configure("TSpinbox", fieldbackground=PANEL, background=PANEL,
                    foreground=INK, bordercolor=LINE, lightcolor=LINE,
                    darkcolor=LINE, arrowcolor=SECONDARY, padding=5)


def _checks(style: ttk.Style) -> None:
    rounded.check_style(style, "Rounded.TCheckbutton", 15, SURFACE, PANEL, LINE, ACCENT)
    style.configure("Rounded.TCheckbutton", background=SURFACE, foreground=INK,
                    padding=(0, 4, 8, 4))
    style.map("Rounded.TCheckbutton", background=[("active", SURFACE)])

    rounded.check_style(style, "OnCard.TCheckbutton", 15, PANEL, PANEL, LINE, ACCENT)
    style.configure("OnCard.TCheckbutton", background=PANEL, foreground=INK,
                    padding=(0, 4, 8, 4))
    style.map("OnCard.TCheckbutton", background=[("active", PANEL)])

    style.configure("OnCard.TRadiobutton", background=PANEL, foreground=INK,
                    indicatorbackground=PANEL, indicatorforeground=ACCENT,
                    upperbordercolor=LINE, lowerbordercolor=LINE,
                    indicatormargin=(0, 0, 6, 0), padding=(0, 4, 8, 4))
    style.map("OnCard.TRadiobutton", background=[("active", PANEL)],
              indicatorbackground=[("selected", PANEL), ("active", PANEL)])
