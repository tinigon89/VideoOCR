"""Chạy bằng dòng lệnh, dùng chung nhân xử lý với giao diện."""

from __future__ import annotations

import argparse
import sys
import threading

from . import pipeline
from .ocr import Region
from .config import CHINESE_VARIANTS, COMPUTE_TYPES, MODELS, Settings

_PREFIX = {"info": "  ", "warn": "!  ", "error": "x  ", "success": "OK "}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="videoocr",
        description="Quét thư mục video, nhận dạng giọng nói và xuất phụ đề SRT.",
    )
    parser.add_argument("folder", nargs="?", help="Thư mục chứa video")
    parser.add_argument("--gui", action="store_true", help="Mở giao diện cửa sổ")
    parser.add_argument("--model", choices=MODELS, help="Model Whisper (mặc định large-v3)")
    parser.add_argument("--language", "-l", help="Mã ngôn ngữ, vd: zh, en. Bỏ qua để tự phát hiện")
    parser.add_argument("--auto-language", action="store_true", help="Tự phát hiện ngôn ngữ")
    parser.add_argument("--chinese", choices=[code for _, code in CHINESE_VARIANTS],
                        help="Kiểu chữ Trung: s giản thể, t phồn thể, none giữ nguyên")
    parser.add_argument("--compute-type", choices=COMPUTE_TYPES)
    parser.add_argument("--device", choices=["auto", "cuda", "cpu"])
    parser.add_argument("--batch-size", type=int)
    parser.add_argument("--beam-size", type=int)
    parser.add_argument("--no-recursive", action="store_true", help="Không quét thư mục con")
    parser.add_argument("--overwrite", action="store_true", help="Ghi đè file .srt đã có")
    parser.add_argument("--no-vad", action="store_true",
                        help="Tắt lọc khoảng lặng: cắt âm thanh đều mỗi 20 giây, không nghe lại chỗ sót")
    parser.add_argument("--no-gap-fill", action="store_true",
                        help="Bỏ qua những đoạn bộ lọc khoảng lặng cho là chỉ có nhạc")
    parser.add_argument("--ocr", action="store_true",
                        help="Đọc phụ đề in sẵn trên hình thay vì nghe tiếng")
    parser.add_argument("--ocr-region", metavar="X,Y,R,C",
                        help="Vùng phụ đề theo tỉ lệ khung hình: trái, trên, rộng, cao "
                             "(mặc định 0.05,0.75,0.9,0.22 là đáy khung hình)")
    parser.add_argument("--ai-after-all", action="store_true",
                        help="Nhận dạng hết cả loạt rồi mới dịch/biên tập, trả Whisper "
                             "khỏi card trước (cho LLM trên máy có thêm VRAM)")
    parser.add_argument("--separate-vocals", action="store_true",
                        help="Tách giọng khỏi nhạc nền trước khi nhận dạng "
                             "(cần cài setup_gpu.bat, chạy bằng GPU)")
    parser.add_argument("--no-speakers", action="store_true",
                        help="Không nhận người nói (giọng nam/nữ)")
    parser.add_argument("--no-speaker-file", action="store_true",
                        help="Không giữ file .speakers.json cạnh phụ đề")
    parser.add_argument("--speakers-only", action="store_true",
                        help="Chỉ nhận người nói cho phụ đề có sẵn (.srt, .stt hoặc nhúng trong "
                             "phim) và ghi .speakers.json; không nhận dạng, không dịch")
    parser.add_argument("--keep-junk", action="store_true", help="Không lọc câu rác")
    parser.add_argument("--prompt", help="Câu mồi cho model")
    parser.add_argument("--model-dir",
                        help="Thư mục lưu model. Bỏ trống là models\ cạnh app")
    group = parser.add_argument_group("Dịch tiếng Việt bằng Gemini")
    group.add_argument("--translate", action="store_true",
                       help="Dịch sang tiếng Việt sau khi nhận dạng, xuất ra phim.vi.srt")
    group.add_argument("--translate-only", action="store_true",
                       help="Chỉ dịch các file .srt đã có, không nhận dạng lại")
    group.add_argument("--gemini-key", action="append", metavar="KEY",
                       help="API key Gemini. Lặp lại tham số này để thêm nhiều key")
    group.add_argument("--gemini-model", help="Model Gemini (mặc định gemini-2.5-flash)")
    group.add_argument("--translate-batch", type=int, metavar="N",
                       help="Số dòng gửi mỗi lượt gọi API (mặc định 200)")

    group = parser.add_argument_group("LLM chạy trên máy (LM Studio, Ollama) thay cho Gemini")
    group.add_argument("--ai", choices=("gemini", "local"),
                       help="AI dùng để dịch và biên tập (mặc định theo cài đặt đã lưu)")
    group.add_argument("--local-url", metavar="URL",
                       help="Địa chỉ máy chủ kiểu OpenAI (mặc định http://localhost:1234/v1)")
    group.add_argument("--local-model", metavar="TÊN",
                       help="Tên model trên máy; bỏ trống thì dùng model đang nạp")

    group = parser.add_argument_group("Văn bản: chép lời, AI biên tập, xuất .docx")
    group.add_argument("--docx", action="store_true",
                       help="Chép lời ra phim.txt, nhờ AI sửa chính tả và chia đoạn, "
                            "xuất phim.docx có trang tóm tắt")
    group.add_argument("--docx-from-txt", action="store_true",
                       help="Không nhận dạng lại, chỉ biên tập lại từ các file .txt đã có")
    group.add_argument("--doc-language", metavar="CODE",
                       help="Ngôn ngữ nói cho chế độ văn bản (mặc định vi)")
    group.add_argument("--no-summary", action="store_true",
                       help="Không thêm trang tóm tắt ý chính")
    group.add_argument("--plain", action="store_true",
                       help="Trình bày đơn giản, không dàn trang kiểu tạp chí")

    return parser


def settings_from_args(args: argparse.Namespace) -> Settings:
    settings = Settings.load()

    if args.folder:
        settings.input_dir = args.folder
    if args.model:
        settings.model = args.model
    if args.auto_language:
        settings.language = None
    elif args.language:
        settings.language = args.language
    if args.chinese:
        settings.chinese_variant = args.chinese
    if args.compute_type:
        settings.compute_type = args.compute_type
    if args.device:
        settings.device = args.device
    if args.batch_size:
        settings.batch_size = args.batch_size
    if args.beam_size:
        settings.beam_size = args.beam_size
    if args.prompt is not None:
        settings.initial_prompt = args.prompt
    if args.model_dir is not None:
        settings.model_dir = args.model_dir
    if args.gemini_key:
        settings.gemini_keys = list(args.gemini_key)
    if args.gemini_model:
        settings.gemini_model = args.gemini_model
    if args.ai:
        settings.ai_provider = args.ai
    if args.local_url:
        settings.local_url = args.local_url
    if args.local_model:
        settings.local_model = args.local_model
    if args.local_url or args.local_model:
        settings.ai_provider = args.ai or "local"
    if args.translate_batch:
        settings.translate_batch_size = args.translate_batch
    if args.translate or args.translate_only:
        settings.translate_enabled = True
    if args.doc_language:
        settings.doc_language = args.doc_language
    if args.no_summary:
        settings.doc_summary = False
    if args.plain:
        settings.doc_magazine = False

    if args.no_recursive:
        settings.recursive = False
    if args.overwrite:
        settings.overwrite = True
    if args.no_vad:
        settings.vad_filter = False
    if args.no_gap_fill:
        settings.vad_gap_fill = False
    if args.separate_vocals:
        settings.vocal_separation = True
    if args.no_speakers:
        settings.speaker_detection = False
    if args.no_speaker_file:
        settings.speaker_export = False
    if args.ai_after_all:
        settings.ai_after_all = True
    if args.ocr:
        settings.subtitle_source = "ocr"
    if args.ocr_region:
        try:
            values = [float(v) for v in args.ocr_region.split(",")]
        except ValueError:
            values = []
        if len(values) != 4:
            raise SystemExit("--ocr-region cần 4 số cách nhau bằng dấu phẩy, ví dụ 0.05,0.75,0.9,0.22")
        settings.ocr_region = Region.from_list(values).to_list()
    if args.keep_junk:
        settings.filter_hallucinations = False

    return settings


def force_utf8_console() -> None:
    """Console Windows mặc định là cp1252, in tiếng Việt vào đó sẽ văng lỗi."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _report(event: pipeline.Event) -> None:
    if event.kind == "file_progress":
        return  # Thanh tiến trình chỉ có ý nghĩa trong GUI.
    if not event.message:
        return
    print(f"{_PREFIX.get(event.level, '  ')}{event.message}", flush=True)


def main(argv: list[str] | None = None) -> int:
    force_utf8_console()
    args = build_parser().parse_args(argv)

    if args.gui or not args.folder:
        from .gui import main as gui_main

        return gui_main()

    settings = settings_from_args(args)
    settings.save()

    if args.docx or args.docx_from_txt:
        def action(settings, emit, cancel):
            return pipeline.run_documents(settings, emit=emit, cancel=cancel,
                                          from_text=args.docx_from_txt)
    elif args.speakers_only:
        action = pipeline.label_speakers
    elif args.translate_only:
        action = pipeline.translate_existing
    else:
        action = pipeline.run
    try:
        summary = action(settings, emit=_report, cancel=threading.Event())
    except KeyboardInterrupt:
        print("\nĐã huỷ.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        return 1

    for video, reason in summary.failed:
        print(f"x  {video.name}: {reason}", file=sys.stderr)

    return 1 if summary.failed else 0
