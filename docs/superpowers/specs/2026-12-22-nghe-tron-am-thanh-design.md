# Nghe trọn âm thanh theo đoạn cắt ở quãng lặng

Ngày: 2026-12-22. Trạng thái: đã làm (commit c62e07c).

## Vì sao làm

Phụ đề "Wuthering Waves Story Cinematics _ Dawn Arrives" bị vụn và mất câu: 62 khối, 13 khối chỉ một chữ ("Once", "Dusty", "A", "The"), câu bị cắt đôi ("Once" ở giây 15, "upon a time" ở giây 21), mất cả câu "We've heard this dusty old story", "The harder you strive, the closer the storm".

## Nguyên nhân

1. VAD (Silero, qua faster-whisper) bỏ sót lời thoại chìm trong nhạc nền to. Hạ ngưỡng xuống 0,3 hay 0,2 vẫn không lấy lại được hai câu trên.
2. `BatchedInferencePipeline` với `vad_filter=True` nối các khúc lời VAD giữ lại vào chung một cửa sổ 30 giây, kể cả khi chúng cách nhau vài phút (một segment trả về kéo dài từ giây 61 tới 229). Whisper nghe tiếng chắp vá nên rơi chữ ở chỗ nối và mốc giờ từng chữ nhảy lung tung: "The" ở giây 75, "closer you" ở 184, "wish to lose" ở 201 thành một câu.
3. Lượt "nghe lại khoảng trống" cũ chỉ nghe quãng từ 6 giây không ra chữ, và chỉ giữ chữ rơi vào quãng trống, nên vá được một phần và đẻ ra khối một chữ ở mép.
4. Lỗi kèm theo: `--no-vad` hỏng hẳn, vì chế độ theo lô không có `clip_timestamps` thì báo "No clip timestamps found".

## Cách làm

- Whisper nghe trọn âm thanh qua `clip_timestamps`, `vad_filter=False`. VAD chỉ còn hai việc: chọn chỗ cắt và đánh dấu đâu chắc chắn là lời nói.
- `plan_clips`: phủ kín thời lượng, đoạn tối đa `CLIP_LONGEST` = 20 giây, ngắn nhất `CLIP_SHORTEST` = 5 giây, cắt ở giữa quãng lặng rộng nhất trong tầm với. Không có thông tin VAD thì cắt đều.
- `split_quiet`: đoạn VAD không thấy lời nào cắt nhỏ `QUIET_CLIP` = 10 giây. Chạy theo lô thì cả đoạn dùng chung `no_speech_prob`, đoạn ngắn cho chỉ số sát chỗ hơn và bắt được lời bài hát thay vì bịa "Thank you.".
- Câu có từ 30% thời gian trùng lời VAD nghe thấy thì giữ. Câu còn lại qua `looks_made_up`: câu rác, lặp, `compression_ratio` > 2,4, `avg_logprob` < -1,0, hoặc `no_speech_prob` > 0,6 mà `avg_logprob` < -0,3. Ngưỡng -0,3 giữ được câu thật chìm trong nhạc (Hsin: 0,74 và -0,15) mà vẫn bỏ câu bịa (0,82 và -0,93).
- `missed_speech` + `_hear_again`: chỗ VAD nghe thấy lời mà không có chữ nào, từ `RETRY_MIN` = 1,5 giây, được nghe lại riêng, nới mép 0,3 giây, **không dùng câu mồi**. Đoạn 206–233 giây của phim ngắn Huangguo có câu mồi `以下是普通话的句子。` thì Whisper chỉ ra câu cuối; bỏ câu mồi thì ra đủ.
- Không biết ngôn ngữ thì đoán bằng `Transcriber.detect_language` (bỏ nhạc bằng VAD trước), vì chế độ theo lô tự đoán trên 30 giây đầu, có thể toàn nhạc.
- Ô *Nghe lại đoạn bị lọc* (`vad_gap_fill`) giờ nghĩa là có nghe các đoạn VAD cho là chỉ có nhạc hay không. Tắt *Lọc khoảng lặng* thì cắt đều 20 giây, lọc câu bịa ở mọi câu, không nghe lại.

## Số liệu

So trên 7 video: Dawn, Hsin, Hiyuki, Qingxiao (cinematic, tiếng Anh), Gemini Man (phim Mỹ), phim mèo đen và Huangguo (phim ngắn tiếng Trung, chọn `zh` có câu mồi). "Câu cũ không còn" là khối của bản cũ không có khối mới nào chồng lên về thời gian; phần lớn là khối vụn nay nằm trong câu đầy đủ.

| Cấu hình | Câu cũ không còn |
|---|---|
| Đoạn 30 giây, không nghe lại | 60 |
| Đoạn 20 giây | 45 |
| Đoạn 15 giây | 51 |
| Đoạn 10 giây | 46 |
| 20 giây + đoạn nhạc 10 giây + nghe lại (chọn) | 40 |

Bật và tắt VAD với cấu hình đã chọn: 3072 chữ so với 2852. Tắt VAD mất cả đoạn mở đầu phim mèo đen, đoạn 200–217 giây của Huangguo, mấy câu "Valery Dormov…" của Gemini Man; được thêm vài câu ngắn và vài câu bịa. Vì vậy README khuyên để bật.

Thời gian nhận dạng gần như không đổi: Dawn (6 phút) 4,2 giây so với 5,3 giây trên RTX 4090.

## Còn tồn tại

- Vài câu cảm thán ngắn vẫn hụt ("Come on!", "Hey, drop it!", "噢!").
- Thỉnh thoảng câu bịa lọt qua ở đoạn nhạc khi Whisper chấm chắc chữ ("You are dead.").
- Whisper vẫn chập chờn theo từng cửa sổ; lượt nghe lại chỉ vá chỗ VAD có nghe thấy lời.

## Kiểm thử

`tests/test_gapfill.py`: chia đoạn (phủ kín, không cắt ngang lời, cắt đều khi không có VAD, không để đoạn cuối quá ngắn), cắt nhỏ đoạn nhạc, tìm chỗ sót, lọc câu bịa, giữ câu VAD nghe thấy, tắt *Nghe lại đoạn bị lọc*, tắt VAD, đoán ngôn ngữ, đường tuần tự, nghe lại không câu mồi.
