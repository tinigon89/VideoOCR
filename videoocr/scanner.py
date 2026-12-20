"""Quét thư mục tìm video và quyết định file nào cần xử lý.

Sơ đồ file của một video:

* ``phim.stt`` - bản nguyên ngữ do nhận dạng giọng nói tạo ra. Đây là bản trung
  gian; đuôi .stt cố tình khác .srt để trình phát không tự nạp nhầm, và để nhìn
  vào thư mục là biết ngay file nào đã xong file nào còn dở.
* ``phim.srt`` - bản cuối cùng, cái mà trình phát sẽ dùng. Có bật dịch thì đây
  là tiếng Việt, không bật thì chính là bản nguyên ngữ.

Chế độ văn bản có sơ đồ riêng:

* ``phim.txt`` - bản chép lời thô, mỗi dòng một câu, đúng như máy nghe được.
* ``phim.docx`` - bản đã qua AI biên tập, chia đoạn, kèm trang tóm tắt.

Chế độ văn bản còn nhận file văn bản lẻ, không có video đi kèm - bỏ hẳn bước
nhận dạng:

* ``bai.txt`` - AI biên tập, tóm tắt, dàn trang rồi ghi ``bai.docx``.
* ``bai.docx`` - đã là văn bản biên tập xong; AI chỉ tóm tắt và dàn trang lại,
  ghi ra ``bai (dàn trang).docx`` cho khỏi đè lên bản gốc.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .config import DOCX_SUFFIX, STT_SUFFIX, TXT_SUFFIX, VIDEO_EXTENSIONS


@dataclass(frozen=True)
class Job:
    video: Path
    stt: Path           # bản nguyên ngữ, trung gian
    srt: Path           # bản cuối cùng
    needs_transcribe: bool = True


# Tài liệu ghi ra khi đầu vào là một file .docx: đặt tên khác cho khỏi đè bản gốc.
LAYOUT_TAG = " (dàn trang)"


@dataclass(frozen=True)
class DocJob:
    """Một việc ở chế độ văn bản: video, hoặc file .txt/.docx lẻ.

    ``video`` là file đầu vào (và là khoá của dòng trên bảng), kể cả khi đó là
    .txt hay .docx. ``source_docx``: đầu vào là tài liệu đã biên tập, chỉ cần
    tóm tắt và dàn trang lại.
    """

    video: Path
    txt: Path           # bản chép lời thô
    docx: Path          # tài liệu đã biên tập
    needs_transcribe: bool = True
    source_docx: Path | None = None


@dataclass(frozen=True)
class Entry:
    """Một video cùng thông tin để hiển thị trong bảng."""

    video: Path
    stt: Path
    srt: Path
    size: int
    has_stt: bool
    has_srt: bool
    relative: str      # đường dẫn tương đối so với thư mục gốc, để hiện cho gọn
    txt: Path | None = None
    docx: Path | None = None
    has_txt: bool = False
    has_docx: bool = False
    kind: str = "video"   # "video", hoặc "txt"/"docx" cho file văn bản lẻ


def srt_path_for(video: Path) -> Path:
    """video.mp4 -> video.srt, bản cuối cùng nằm cùng thư mục."""
    return video.with_suffix(".srt")


def stt_path_for(video: Path) -> Path:
    """video.mp4 -> video.stt, bản nguyên ngữ trung gian."""
    return video.with_suffix(STT_SUFFIX)


def txt_path_for(video: Path) -> Path:
    """video.mp4 -> video.txt, bản chép lời thô."""
    return video.with_suffix(TXT_SUFFIX)


def docx_path_for(video: Path) -> Path:
    """video.mp4 -> video.docx, tài liệu đã biên tập."""
    return video.with_suffix(DOCX_SUFFIX)


def layout_path_for(source: Path) -> Path:
    """bai.docx -> bai (dàn trang).docx"""
    return source.with_name(source.stem + LAYOUT_TAG + DOCX_SUFFIX)


def kind_of(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == TXT_SUFFIX:
        return "txt"
    if suffix == DOCX_SUFFIX:
        return "docx"
    return "video"


def has_subtitle(path: Path) -> bool:
    """File rỗng coi như chưa có - nhiều khả năng là tàn dư của lần chạy hỏng."""
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def format_size(num_bytes: int) -> str:
    """1536000000 -> '1,43 GB'. Dùng dấu phẩy thập phân theo kiểu Việt Nam."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.2f}".replace(".", ",") + f" {unit}"
        size /= 1024
    return f"{num_bytes} B"  # pragma: no cover - vòng lặp trên luôn trả về trước


_DIGIT_RUNS = re.compile(r"(\d+)")


def natural_key(text: str) -> tuple:
    """Khoá sắp xếp đọc số ra số, để "Tập 2" đứng trước "Tập 10".

    Sắp theo thứ tự từ điển thuần thì "Tập 10" và "Tập 100" chen lên trước
    "Tập 2" - thứ tự này quyết định cả thứ tự nối khi gộp video nên sai là
    ra một file lộn tùng phèo.

    ``re.split`` với nhóm bắt luôn trả về chữ và số xen kẽ, chữ ở vị trí chẵn
    và số ở vị trí lẻ, nên hai khoá bất kỳ luôn so sánh cùng kiểu với nhau.
    """
    parts = _DIGIT_RUNS.split(text.lower())
    return tuple(int(part) if part.isdigit() else part for part in parts)


def find_videos(root: Path, recursive: bool = True) -> list[Path]:
    """Tất cả file video dưới ``root``, sắp xếp tự nhiên theo đường dẫn."""
    if not root.is_dir():
        raise NotADirectoryError(f"Không phải thư mục: {root}")

    pattern = "**/*" if recursive else "*"
    videos = [
        p for p in root.glob(pattern)
        if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
    ]
    return sorted(videos, key=lambda p: natural_key(str(p)))


def find_text_sources(root: Path, recursive: bool = True) -> list[Path]:
    """File .txt và .docx lẻ: không có video cùng tên đứng cạnh.

    .txt và .docx cạnh video là kết quả của chính app nên không tính. .docx có
    .txt cùng tên cũng vậy (đó là bản .txt đã biên tập ra), và bản "(dàn trang)"
    là đầu ra của một .docx khác. File tạm của Word (~$...) bỏ qua.
    """
    if not root.is_dir():
        raise NotADirectoryError(f"Không phải thư mục: {root}")

    pattern = "**/*" if recursive else "*"
    files = [p for p in root.glob(pattern)
             if p.is_file() and p.suffix.lower() in (TXT_SUFFIX, DOCX_SUFFIX)]
    stems = {}
    for path in root.glob(pattern):
        if path.is_file() and path.suffix.lower() in VIDEO_EXTENSIONS:
            stems.setdefault(path.parent, set()).add(path.stem.lower())

    sources: list[Path] = []
    for path in files:
        siblings = stems.get(path.parent, set())
        if path.name.startswith("~$") or path.stem.lower() in siblings:
            continue
        if path.suffix.lower() == DOCX_SUFFIX:
            if path.stem.endswith(LAYOUT_TAG) or path.with_suffix(TXT_SUFFIX).is_file():
                continue
        sources.append(path)
    return sorted(sources, key=lambda p: natural_key(str(p)))


def plan_jobs(videos: list[Path], overwrite: bool = False) -> tuple[list[Job], list[Path]]:
    """Chia danh sách video thành (cần làm, bỏ qua vì đã có bản cuối).

    Video nào đã có sẵn ``.stt`` thì không nhận dạng lại - lần chạy trước đã làm
    phần nặng nhất rồi, chỉ còn thiếu bước sau.
    """
    todo: list[Job] = []
    skipped: list[Path] = []

    for video in videos:
        srt = srt_path_for(video)
        stt = stt_path_for(video)

        if has_subtitle(srt) and not overwrite:
            skipped.append(video)
            continue

        todo.append(Job(
            video=video,
            stt=stt,
            srt=srt,
            needs_transcribe=overwrite or not has_subtitle(stt),
        ))

    return todo, skipped


def plan_documents(videos: list[Path], overwrite: bool = False
                   ) -> tuple[list[DocJob], list[Path]]:
    """Như ``plan_jobs`` nhưng cho chế độ văn bản.

    Đã có .txt thì không nhận dạng lại, chỉ làm lại phần biên tập và xuất file.
    Ghi đè thì làm lại cả hai, vì người dùng muốn kết quả mới từ đầu.
    """
    todo: list[DocJob] = []
    skipped: list[Path] = []

    for video in videos:
        job = doc_job_for(video, needs_transcribe=overwrite or not has_subtitle(
            txt_path_for(video)))
        if has_subtitle(job.docx) and not overwrite:
            skipped.append(video)
            continue
        todo.append(job)

    return todo, skipped


def doc_job_for(path: Path, needs_transcribe: bool = False) -> DocJob:
    """Việc ở chế độ văn bản cho một đầu vào: video, .txt hoặc .docx."""
    kind = kind_of(path)
    if kind == "docx":
        return DocJob(video=path, txt=txt_path_for(path), docx=layout_path_for(path),
                      needs_transcribe=False, source_docx=path)
    if kind == "txt":
        return DocJob(video=path, txt=path, docx=docx_path_for(path), needs_transcribe=False)
    return DocJob(video=path, txt=txt_path_for(path), docx=docx_path_for(path),
                  needs_transcribe=needs_transcribe)


def scan_entries(root: Path, recursive: bool = True, documents: bool = False) -> list[Entry]:
    """Danh sách video kèm dung lượng và tình trạng phụ đề, để hiện lên bảng.

    ``documents``: thêm cả file .txt/.docx lẻ (cho chế độ văn bản), xếp sau video.
    """
    entries: list[Entry] = []
    paths = find_videos(root, recursive=recursive)
    if documents:
        paths += find_text_sources(root, recursive=recursive)

    for video in paths:
        try:
            size = video.stat().st_size
        except OSError:
            size = 0
        try:
            relative = str(video.relative_to(root))
        except ValueError:  # pragma: no cover - find_videos luôn trả về file trong root
            relative = video.name

        stt, srt = stt_path_for(video), srt_path_for(video)
        job = doc_job_for(video)
        txt, docx = job.txt, job.docx
        entries.append(Entry(
            video=video,
            stt=stt,
            srt=srt,
            size=size,
            has_stt=has_subtitle(stt),
            has_srt=has_subtitle(srt),
            relative=relative,
            txt=txt,
            docx=docx,
            has_txt=has_subtitle(txt),
            has_docx=has_subtitle(docx),
            kind=kind_of(video),
        ))

    return entries
