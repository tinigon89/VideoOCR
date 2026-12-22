# Nhận người nói và giọng nam/nữ để AI dịch xưng hô đúng

Ngày: 2026-12-21. Trạng thái: đã làm. Bổ sung đoán người nghe ngày 2026-12-22 (commit 543fda5), xem cuối tài liệu.

## Vì sao làm

AI dịch hiện chỉ thấy chữ, không biết ai đang nói, nên thường mặc định người nói là nam.

Video thử là "Wuthering Waves Cinematic Short _ Hsin's Trail". Mọi giọng trong video đều là nữ, nhưng bản dịch vẫn ra:

- "I was struck… / I vowed…" thành "anh đã bị ấn tượng / anh thề" (người nói xưng sai);
- "Thank you." thành "Cảm ơn anh." (gọi người nghe sai, hai lần);
- "Let me hold them… for me too" thành "Hãy để anh giữ lấy… cả em nữa".

Người dùng muốn app biết cả giọng nam hay nữ lẫn từng người nói. Hai lỗi trên khác nhau:

- Lỗi xưng của người nói: sửa được chỉ với thông tin nam/nữ.
- Lỗi gọi người nghe: AI cần biết câu trước và câu sau do ai nói.

Vì vậy nhãn phải phân biệt từng người, không chỉ ghi nam hay nữ.

## Mục tiêu

- Mỗi câu phụ đề có nhãn người nói ổn định trong cả video, kèm giới tính của người đó, ví dụ `N1 · nữ`.
- Nhãn được gửi kèm từng câu cho AI dịch (Gemini và LLM trên máy), cùng quy tắc xưng hô theo người nói và người nghe.
- Áp dụng cho cả lúc vừa nhận dạng xong và lúc bấm dịch lại bản `.stt` có sẵn.
- Ghi thông tin người nói ra file `<video>.speakers.json` cạnh `.srt` (mặc định bật). Nhờ đó MC3D Player của người dùng (`H:\Projects\MC3D Player\Mobile`), lúc đọc phụ đề bằng giọng AI, chọn được giọng nam hay nữ, thậm chí mỗi người một giọng. Định dạng file là hợp đồng giữa hai app, ghi rõ ở dưới.
- Máy tester tải model không cần token Hugging Face.
- Chạy nhanh: khoảng 1–2 phút cho 1 giờ video trên card 12 GB.

## Không làm (lần này)

- Không gắn nhãn người nói vào file `.srt` cuối cùng. Người xem không thấy `N1:` trên phụ đề. Thông tin cho trình phát nằm ở file JSON riêng: SRT không có chỗ cho ghi chú, và mẹo giấu nhãn kiểu `{\...}` mỗi trình phát xử lý một khác, lỡ hiện ra là hỏng phụ đề. Còn MC3D (Media3) nhận chữ đã qua bộ đọc phụ đề, nên nhãn giấu kiểu đó cũng không tới được phần đọc giọng.
- Không sửa MC3D Player. Người dùng tự làm bên đó theo định dạng JSON ở dưới.
- Không gắn nhãn cho chế độ văn bản (.txt/.docx). Có thể làm sau, chẳng hạn chép lời kiểu "Người 1: …".
- Không cho người dùng đặt tên hay sửa giới tính từng người trong app. Muốn ép thì vẫn ghi vào ô "Hướng dẫn dịch".
- Không nhận độ tuổi hay giọng trẻ con.

## Điều không được để xảy ra

- **Không làm hỏng việc dịch.** Nhận người nói lỗi, thiếu thư viện hay hết VRAM thì video vẫn dịch như hôm nay, không nhãn, chỉ ghi một dòng cảnh báo vào nhật ký.
- **Không ghi gì lạ cạnh video ngoài `.speakers.json`** (xem phần File kèm theo), và không để file này lệch với `.srt` đang có.
- **Không bắt máy tester đăng nhập Hugging Face.**
- **"Hướng dẫn dịch" luôn được ưu tiên hơn nhãn tự nhận.**

## Các hướng đã cân nhắc

Cả ba hướng đã chạy thử trên hai đoạn:

- **Video Hsin:** 6 phút, toàn giọng nữ, 45 câu.
- **Phim Gemini Man:** 15 phút, cả nam lẫn nữ, 215 câu. Có 13 câu được chấm tay. Chấm bằng cách đọc lời thoại tiếng Việt để đoán người nói, chưa nghe lại.

| Hướng | Hsin | Gemini Man (13 câu chấm tay) | Chi phí |
|---|---|---|---|
| A. Cao độ giọng từng câu | 3 câu nhầm thành nam (câu ngắn, có nhạc) | 10/13 | Gần như 0 giây, không cần model |
| A+B. Dấu vân tay giọng ECAPA (speechbrain), gom cụm, rồi bỏ phiếu cao độ | 45/45 | 11/13; tách thành 27–31 cụm cho vài nhân vật | 1–3 giây, 170 MB VRAM |
| **A+C. pyannote community-1 tách người nói, rồi bỏ phiếu cao độ cho từng người** | **0 câu nhầm** | **13/13**; 10–11 người, nhãn ổn định (Henry luôn P09, khoảng 100 Hz; Danny luôn P10, khoảng 186 Hz) | 8 giây cho 6 phút, 18 giây cho 15 phút, 1,6 GB VRAM, model 32 MB |

Chạy trên bản đã tách nền (BS-RoFormer) không giúp gì rõ, mà tốn thêm vài phút.

**Người dùng chọn A+C.** B bị loại vì tách vụn trên phim. A đứng riêng thì nhầm ở câu ngắn và câu có nhạc. A chỉ dùng để quyết định nam/nữ cho cả một người, không dùng cho từng câu.

## Thiết kế

### Thư viện và model

- Thêm `pyannote.audio>=4.2` vào `requirements-gpu.txt`, cài bằng `setup_gpu.bat` như tách nền.
  - Lý do: cần torch, mà torch chỉ có sau `setup_gpu.bat`.
  - Đã thử: pyannote.audio 4.2.0 chạy với torch 2.11.0+cu128 hiện có, pip không đổi bản torch.
  - pip tự kéo theo `torchaudio` bản CPU. Builder kiểm tra xem bước 1 của `setup_gpu.bat` có nên cài `torchaudio` từ kho cu128 cho khớp không. Bản chạy thử dùng torchaudio CPU vẫn chạy.
- Model lấy từ bản sao công khai `Tinigon/pyannote-diarization-community-1`.
  - Đây là bản chép nguyên `pyannote/speaker-diarization-community-1`, giấy phép CC-BY-4.0, không khoá cổng.
  - Tải bằng `huggingface_hub.snapshot_download(..., token=False)` về `<thư mục model>\nguoi-noi\`, cạnh `tach-nen\` hiện có.
  - Sau khi tải, nạp bằng `Pipeline.from_pretrained(<thư mục cục bộ>)`, không cần mạng.
  - Lần đầu ghi nhật ký: "tải khoảng 32 MB".
- Luôn đưa âm thanh vào pyannote dưới dạng sóng trong bộ nhớ: `{"waveform": tensor (1, n), "sample_rate": 16000}`. Không đưa đường dẫn file, để tránh `torchcodec` đòi DLL của ffmpeg.
- Tắt thu thập số liệu của pyannote (README có nhắc `PYANNOTE_METRICS_ENABLED`). Builder xác minh tên biến và giá trị đúng.
- Import pyannote chậm, nên chỉ import khi thật sự chạy (giống `separator.py`).
- Có hàm `available()` dạng `find_spec("pyannote.audio")`, chưa cài thì báo bằng một câu gợi ý.

### Module mới `videoocr/speakers.py`

Phần tính toán không dính GUI, test được riêng:

- **Tách người nói:** nạp pipeline và chạy trên WAV 16 kHz mono, trả về danh sách lượt nói `(start, end, nhãn pyannote)`.
- **Cao độ:**
  - Tự cài bằng numpy, tự tương quan (autocorrelation) như bản chạy thử: khung 40 ms, bước 10 ms, dải 70–400 Hz, độ tương quan trên 0,45.
  - Bỏ các khung nhỏ hơn `max(0,003; 0,3 × phân vị 90 độ to của đoạn)`. Ngưỡng cố định 0,02 bỏ trống gần hết câu thoại trong phim.
- **Giới tính của một người:**
  - Lấy trung vị cao độ trên **mọi lượt nói** của người đó, không chỉ trong khung câu phụ đề.
  - Dưới 160 Hz là `nam`, trên 170 Hz là `nữ`, ở giữa hoặc ít hơn 50 khung có giọng là `chưa rõ`.
  - Đã chạy lại bản thử với đúng ngưỡng này: Hsin vẫn 0 câu nhầm (5 câu hát không gán được người), Gemini Man vẫn 13/13. Bảng phía trên được làm với ngưỡng cũ (165 Hz, 8 khung).
  - Builder được chỉnh hai ngưỡng này, miễn hai đoạn thử vẫn ra kết quả như bảng trên.
- **Gán người cho câu:**
  - Mỗi câu `.stt` lấy người có tổng thời gian chồng lên câu dài nhất.
  - Không chồng lên ai thì lấy lượt nói gần nhất trong vòng 1 giây.
  - Vẫn không có thì để trống, ví dụ câu hát mà pyannote không coi là lời nói.
- **Đặt tên nhãn:** `N1`, `N2`… theo thứ tự xuất hiện đầu tiên trong video, không giữ tên `SPEAKER_07` của pyannote.
- Thư viện chưa cài hoặc model chưa tải được thì báo lỗi riêng (`SpeakerError`). Pipeline bắt lỗi này và chỉ ghi cảnh báo.

### File kèm theo: `<video>.speakers.json`

Ví dụ `phim.mp4` thì có `phim.speakers.json`. Mỗi câu trong file ứng với đúng một câu trong `.stt` và trong `.srt`: bước dịch giữ nguyên số khối và mốc thời gian, nên một file dùng được cho cả hai.

**Vòng đời**
- Được ghi cùng lúc với `.stt`, ngay sau khi nhận người nói xong.
- **Ô "Lưu cho trình phát" bật (mặc định):** file được giữ lại cạnh `.srt` cuối cùng, kể cả khi `.stt` bị xoá sau khi dịch.
- **Ô đó tắt:** file chỉ là file trung gian, bị xoá cùng lúc `.stt` bị xoá (tắt "giữ .stt" và dịch xong), hoặc khi `.stt` được đổi thành `.srt` lúc không dịch.
- **Không để file cũ lệch với `.srt` mới.** Mỗi khi app ghi `.srt` mới cho một video mà lần này không có kết quả người nói (lỗi, thiếu thư viện, tuỳ chọn tắt), thì xoá `.speakers.json` cũ của video đó.
- Nhận dạng lại thì ghi đè.
- Video bị bỏ qua vì đã có phụ đề thì không đụng tới file.

Nhờ vậy "Dịch bản .stt có sẵn" dùng lại được nhãn mà không phải chạy lại.

**Định dạng (hợp đồng với MC3D Player, phiên bản 1)**

```json
{
  "version": 1,
  "generator": "VideoOCR",
  "model": "Tinigon/pyannote-diarization-community-1",
  "speakers": {
    "N1": {"gender": "female", "hz": 235, "seconds": 73.2},
    "N2": {"gender": "male", "hz": 102, "seconds": 107.5},
    "N3": {"gender": "unknown", "hz": 163, "seconds": 5.0}
  },
  "cues": [
    {"start": 1.70, "end": 6.90, "speaker": "N1"},
    {"start": 7.30, "end": 8.60, "speaker": null}
  ]
}
```

- Mã hoá UTF-8 không BOM. Số thời gian tính bằng giây, làm tròn 2 chữ số sau dấu phẩy, đúng với mốc trong `.srt`.
- `gender` chỉ có ba giá trị `male`, `female`, `unknown`. Dùng chữ tiếng Anh không dấu cho bên Kotlin/Dart dễ so sánh. Giao diện VideoOCR vẫn hiện "nam / nữ / chưa rõ".
- `hz` là cao độ trung vị (số nguyên), hoặc `null` khi không đo được (người đó không có khung nào đủ rõ giọng, ví dụ chỉ thì thầm). Trình phát phải chấp nhận `null`. `seconds` là tổng thời gian nói của người đó.
- `cues` xếp đúng thứ tự câu trong `.srt`; phần tử thứ i ứng với khối phụ đề thứ i. `speaker` là `null` khi không gán được người.
- Tên `N1`, `N2`… chỉ có nghĩa trong một video, đánh số theo thứ tự xuất hiện.
- **Cách trình phát nên dùng:**
  - Ghép theo số thứ tự câu. Nếu số câu khác số khối trong `.srt`, hoặc `start` lệch quá 0,5 giây, thì ghép theo mốc thời gian (câu `.srt` lấy phần tử có khoảng thời gian chồng lên nhiều nhất).
  - Không ghép được thì dùng giọng mặc định.
  - Gặp `version` lớn hơn 1 thì vẫn đọc các trường đã biết, bỏ qua trường lạ. Sau này chỉ được **thêm** trường, không đổi nghĩa trường cũ; muốn đổi nghĩa thì tăng `version`.
- **Khi app tự đọc lại file** (dịch lại, Xem trước): nếu số câu hoặc mốc thời gian không khớp `.stt`/`.srt` (người dùng đã sửa tay) thì gán lại theo mốc thời gian. Không gán được thì bỏ nhãn của câu đó.

### Chạy ở đâu trong quy trình

**Nhận dạng bằng Whisper (`_transcribe_one`):**
- Ngay sau Whisper, trước khi xoá WAV tạm, chạy nhận người nói trên chính WAV gốc đó (bản đã tách audio, không phải bản tách nền).
- Ghi `.speakers.json` cùng lúc với `.stt`.
- Không dịch (chỉ đổi `.stt` thành `.srt`) mà ô "Lưu cho trình phát" bật thì vẫn giữ file JSON cạnh `.srt`.

**Đọc phụ đề trên hình (OCR):** không có WAV sẵn, nên tự tách audio của video ra WAV tạm (`audio.extract_audio`), chạy xong thì xoá.

**Nạp model:**
- Nạp một lần đầu loạt, giữ suốt vòng nhận dạng, trả khỏi card cùng lúc trả Whisper.
- Cùng vị trí với Whisper ở `_release` (chế độ "Nhận dạng hết rồi mới dịch") và ở `finally` của `run`.

**Hết VRAM:** bắt `torch.cuda.OutOfMemoryError` khi chạy pyannote, ghi cảnh báo, bỏ nhãn cho video đó và đi tiếp.
- Không được để lỗi này rơi vào nhánh `OutOfMemoryError` hiện có của `run` (nhánh đó dừng cả loạt).

**Không có CUDA:** chạy bằng CPU, ghi nhật ký "chậm hơn".

**Chạy tiếp từ `.stt` của lần trước** (`_recognize` dùng lại `.stt`, `needs_transcribe` là False): nếu thiếu `.speakers.json` thì chạy nhận người nói trên WAV mà `schedule()` đã tách sẵn (chế độ Whisper), hoặc tự tách audio (chế độ OCR). Như vậy hành vi giống hệt `translate_existing`.

**Dịch lại bản `.stt` có sẵn (`translate_existing`):**
- Có `.speakers.json` thì dùng.
- Chưa có, mà tuỳ chọn đang bật và thư viện đã cài: tách audio từ video, chạy nhận người nói, ghi file rồi mới dịch.
- Dịch xong thì xử lý file JSON theo đúng vòng đời ở trên (giữ cạnh `.srt` hay xoá cùng `.stt`).

**Chạy khi nào:** khi ô nhận người nói bật **và** (có dịch **hoặc** ô "Lưu cho trình phát" bật). Không dịch mà cũng không lưu cho trình phát thì nhãn không dùng vào đâu, nên bỏ qua.

### Gửi cho AI dịch

`SubtitleTranslation.translate` nhận thêm một tham số không bắt buộc: danh sách nhãn song song với `texts` (mỗi phần tử là `N1 · nữ`, hoặc `None`), cùng bảng tóm tắt người nói.

Không có nhãn thì prompt giữ y như hôm nay (các test hiện có không đổi).

Có nhãn thì:

- **Mỗi dòng trong payload** có thêm trường `"nguoi_noi": "N1 (nữ)"`. Câu không có nhãn thì không có trường này.
- **Các câu ngữ cảnh** (12 câu trước lô) cũng mang nhãn, để AI thấy được ai đang nói với ai qua ranh giới lô.
- **Thêm một khối quy tắc vào prompt**, đặt trước "Yêu cầu riêng của người dùng" để yêu cầu riêng vẫn đứng sau và được ưu tiên hơn. Ý chính:
  - Danh sách người nói kèm giới tính và độ dài lời thoại, ví dụ: N1 nữ 73 giây, N2 nam 107 giây.
  - Đại từ người nói tự xưng phải hợp giới tính của người nói: người nói nữ thì không tự xưng "anh".
  - Người nghe thường là người nói câu ngay trước hoặc ngay sau (khác người nói hiện tại). Gọi người nghe theo giới tính của người đó, ví dụ "Cảm ơn chị/cô/em", không mặc định "anh".
  - Nhãn tự động có thể sai ở đoạn có nhạc hoặc câu rất ngắn. Ngữ cảnh lời thoại mâu thuẫn rõ ràng thì tin ngữ cảnh.
  - `chưa rõ` thì đoán theo ngữ cảnh như cũ.
- Gemini và LLM trên máy dùng chung prompt này, vì cả hai đi qua `SubtitleTranslation`.

### Giao diện và cài đặt

- **Hai cài đặt mới, cùng mặc định bật:**
  - `Settings.speaker_detection: bool = True`: nhận người nói. Chạy nhanh và chỉ giúp xưng hô tốt hơn. Chưa cài thư viện thì tự bỏ qua, mỗi lượt chạy chỉ ghi một dòng nhật ký.
  - `Settings.speaker_export: bool = True`: giữ `.speakers.json` cạnh `.srt` cho trình phát. Người dùng chọn mặc định bật.
- **Hai ô tích** ở trang nhận dạng, khu `tools`, cạnh "Tách giọng khỏi nhạc nền":
  - "Nhận người nói (giọng nam/nữ)". Chưa cài thì hiện chữ mờ "chưa cài, chạy setup_gpu.bat", giống ô tách nền.
  - "Lưu cho trình phát (.speakers.json)". Mờ đi, không bấm được, khi ô trên tắt hoặc chưa cài.
  - Thêm vào đoạn gợi ý bên dưới: ô thứ nhất làm gì và tốn khoảng 1–2 phút cho mỗi giờ video; ô thứ hai ghi file kèm `.srt` để trình phát như MC3D Player chọn giọng đọc nam/nữ.
- **CLI:** thêm `--no-speakers` (tắt hẳn) và `--no-speaker-file` (nhận người nói cho AI dịch nhưng không giữ file), theo kiểu các cờ hiện có trong `cli.py`.
- **Nhật ký, mỗi video một dòng**, ví dụ: `Người nói: 4 người (N1 nữ, N2 nữ, N3 nữ, N4 nữ) · 8 giây`.
- **Khung Xem trước:** khi có `.speakers.json` cạnh video, mỗi dòng trong danh sách câu hiện nhãn mờ `N1 nữ` trước nội dung, ở mọi chế độ xem. Không có file thì giữ nguyên như hiện nay. Vì ô "Lưu cho trình phát" mặc định bật, nhãn thường còn cả sau khi dịch xong.

### Cài đặt và tài liệu

- `requirements-gpu.txt`: thêm `pyannote.audio>=4.2`, kèm chú thích.
- `setup_gpu.bat`: cập nhật dòng mô tả. Builder quyết định có thêm `torchaudio` vào bước 1 không (xem phần thư viện).
- `README.md`: thêm mục "Nhận người nói" (làm gì, cài thế nào, nguồn và giấy phép model CC-BY-4.0, ghi công pyannote). Có thêm mục con mô tả định dạng `.speakers.json` phiên bản 1 y như phần trên, để làm trình phát (MC3D Player) đọc theo.

### Kiểm thử

- **Test riêng cho `speakers.py`** dùng dữ liệu giả, không cần pyannote:
  - cao độ của sóng sin 120 Hz và 220 Hz;
  - ngưỡng giới tính và trường hợp `chưa rõ`;
  - gán người cho câu (chồng lấn, lấy gần nhất, để trống);
  - đặt tên `N1`, `N2` theo thứ tự xuất hiện;
  - đọc/ghi `.speakers.json`, và trường hợp `.stt` đã bị sửa.
- **Test prompt:** không nhãn thì prompt y như cũ; có nhãn thì có trường `nguoi_noi`, có khối quy tắc, và khối quy tắc đứng trước "Yêu cầu riêng của người dùng".
- **Test pipeline** với bộ nhận người nói giả:
  - vòng đời `.speakers.json`: ô "Lưu cho trình phát" bật thì còn cạnh `.srt` sau khi dịch và sau khi đổi `.stt` thành `.srt`; tắt thì bị xoá cùng `.stt`; ghi `.srt` mới mà không có kết quả người nói thì xoá file cũ;
  - file ghi ra đúng định dạng phiên bản 1: `gender` chỉ là `male`/`female`/`unknown`, số phần tử `cues` bằng số khối `.srt`, `start`/`end` khớp mốc `.srt`;
  - lỗi và hết VRAM không làm hỏng việc dịch;
  - `translate_existing` dùng file có sẵn;
  - chế độ OCR tự tách audio.
- **Test thật** đánh dấu riêng và tự bỏ qua khi chưa cài pyannote hoặc chưa có model (giống `real_player`): chạy trên một đoạn âm thanh mẫu tạo bằng ffmpeg.
- **Hai đoạn thử và đáp án** (chỉ đọc file ở ổ J, mọi thứ sinh ra đặt trong thư mục tạm):
  - **Hsin:** `J:\Video\Tiktok\Wuthering Waves Cinematic Short _ Hsin's Trail [O2W0r2k_aSM].mp4`, dài 373 giây. Bản dịch cũ (có lỗi "anh") nằm ở file `.srt` cùng tên, gồm 45 câu. Đáp án: mọi người nói đều là nữ.
  - **Gemini Man:** âm thanh của `J:\Video\Gemini Man 2019 1080p 3D Atmos VSUB - 3D_MVC.mk3d`, cắt từ giây 600, dài 900 giây:
    `ffmpeg -ss 600 -t 900 -i <phim> -map 0:a:0 -ac 1 -ar 16000 a.wav`.
    Phụ đề là `J:\Video\GEMINI_MAN_3D_REMUX.srt`, lấy các câu có `600 ≤ start` và `end ≤ 1500` rồi trừ 600 giây, được 215 câu. Đánh số từ 1 theo thứ tự đó.
  - **Đáp án 13 câu Gemini Man** (đoán người nói theo lời thoại tiếng Việt, chưa nghe lại):
    - Henry, nam: câu 84 "Cô sống ở đâu?", 94 "Tôi có một chiếc bovvrider…", 117 "Patterson cử cô tới hả?", 137 "Điều đó không làm cô khó chịu sao?", 142 "Cô muốn quá giang về nhà không?", 155 "Xin chào, tôi là Jack…".
    - Danny, nữ: câu 65 "Hầu hết mấy gã đều thử tặng hoa…", 112 "Tại sao anh lại nói vậy?", 113 "Anh lấy nó ở đâu thế?", 120 "Bố tôi từng phục vụ cho FBI.", 143 "Không, cảm ơn, nhà tôi ngay kia rồi.", 194 "Mày có thể nói tao nghe ngay…", 205 "Điều gì làm anh thấy sợ?…".
    - Ngoài giới tính, các câu của Henry phải chung một nhãn, các câu của Danny chung một nhãn khác. Riêng câu 94, 155 và 194 được phép mang nhãn khác (bản thử cũng vậy).
  - Bản thử (`spike.py`) nằm trong thư mục tạm của phiên làm việc, có thể đã bị xoá. Cách dựng lại đoạn thử ở trên là đủ.
- **Thử tay trước khi giao:**
  - Dịch lại video Hsin. Không còn câu nào tự xưng "anh", và "Thank you." không còn dịch thành "Cảm ơn anh".
  - Chạy đoạn Gemini Man 15 phút. Nhãn Henry/Danny đúng như bảng ở trên.
  - Mở một `.speakers.json` vừa ghi, đối chiếu vài câu với `.srt` cùng tên: cùng số câu, cùng mốc thời gian.
  - Chỉ đọc file trong ổ J. Mọi file sinh ra đặt trong thư mục tạm.

## Bổ sung sau khi làm: đoán người nghe (2026-12-22)

Quy tắc "người nghe thường là người nói ngay trước hoặc ngay sau" để AI tự suy chưa đủ. Nên app tự đoán và gửi kèm từng câu.

- `speakers.addressees(cues, labels, speakers)` đi lùi và đi tới từ mỗi câu, bỏ qua câu cùng người nói và câu không nhãn, dừng khi hai câu liền nhau cách quá `LISTENER_GAP` = 5 giây. Người khác gặp đầu tiên mỗi phía là ứng viên.
- Hai phía cùng một người, hoặc chỉ một phía có: lấy người đó. Hai phía là hai người khác nhau: cùng giới thì lấy người phía trước, khác giới thì không đoán (không gửi gì còn hơn gửi sai).
- `SpeakerMap.listeners` song song với `labels`; `listener_label(i)` trả `N2 (nam)`. Cả `build_map` lẫn `load_file` đều tính, nên `.speakers.json` không đổi định dạng.
- Mỗi dòng gửi AI có thêm `"nguoi_nghe": "N2 (nam)"` khi đoán được. Prompt có thêm một quy tắc giải thích trường này, chỉ khi có ít nhất một câu có người nghe; không có thì prompt không nhắc tới `nguoi_nghe`.
- Kết quả trên Gemini Man: 10/10 câu chấm tay đúng giới tính người nghe; 168 trên 215 câu có nhãn được điền người nghe.

## Để builder tự quyết

- Chia hàm và đặt tên trong `speakers.py`, miễn đúng các hành vi trên.
- Có thêm `torchaudio` bản cu128 vào `setup_gpu.bat` hay không.
- Tinh chỉnh ngưỡng cao độ trong khoảng hợp lý, giữ đúng kết quả trên hai đoạn thử.
- Câu chữ chính xác trong khối quy tắc của prompt, miễn đủ các ý đã nêu.
