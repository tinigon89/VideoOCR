# VideoOCR

Quét cả thư mục video, nhận dạng giọng nói trong audio rồi làm một trong hai việc:

- **Phụ đề** — xuất file `.srt` nằm cạnh từng video, có thể dịch sang tiếng Việt.
  Video đã có phụ đề in sẵn trên hình thì app đọc thẳng chữ đó (OCR) thay vì nghe.
  App nhận ra câu nào do ai nói, giọng nam hay nữ, và đang nói với ai, để AI dịch
  xưng hô đúng ("Cảm ơn chị" thay vì "Cảm ơn anh").
- **Văn bản** — chép lời ra `.txt`, nhờ AI sửa chính tả và chia đoạn, rồi xuất một
  file Word `.docx` trình bày sẵn, có trang tóm tắt ý chính ở cuối.

Phần nhận dạng chạy hoàn toàn trên máy, không gửi gì lên mạng và không tốn phí.
Phần dịch và biên tập dùng Google Gemini nên có gọi ra mạng, và chỉ chạy khi bạn
dùng tới.

---

## Cài đặt

Chạy **`setup.bat`** một lần. Script sẽ tự làm hết:

1. Kiểm tra Python (cần từ 3.9 trở lên)
2. Tạo môi trường ảo `.venv`
3. Cài faster-whisper cùng các thư viện CUDA
4. Tải ffmpeg về thư mục `bin\` nếu máy chưa có
5. Tải trình phát video libmpv về `bin\` cho khung Xem trước
6. Kiểm tra card đồ hoạ và driver

Lần cài đầu tải khoảng 1–2 GB nên hơi lâu. Nếu máy chưa có Python, tải tại
[python.org](https://www.python.org/downloads/) và **nhớ tích ô "Add python.exe to PATH"**.

### Cài thêm cho card NVIDIA

Có card NVIDIA thì chạy thêm **`setup_gpu.bat`** một lần, sau `setup.bat`. Nó cài
PyTorch bản CUDA, `audio-separator`, `pyannote.audio` và đổi `onnxruntime` sang bản GPU,
tải về khoảng 3 GB. Có nó thì được ba thứ:

- [Tách giọng khỏi nhạc nền](#tách-giọng-khỏi-nhạc-nền) trước khi nhận dạng.
- [Đọc phụ đề trên hình](#đọc-phụ-đề-in-sẵn-trên-hình-ocr) bằng GPU, nhanh gấp khoảng 4 lần CPU.
- [Nhận người nói](#nhận-người-nói) (giọng nam hay nữ) để AI dịch xưng hô đúng.

Whisper thì không cần bước này, nó dùng card sẵn từ `setup.bat`. Chạy lại `setup.bat`
sau này cũng không mất bản GPU: nó tự đổi `onnxruntime` về lại bản GPU.

### Chép sang máy khác

Thư mục `.venv` gắn chặt với đường dẫn và máy đã tạo ra nó, chép sang máy khác là
hỏng. Khi mang app sang máy mới, **hãy xoá `.venv` và `bin` rồi chạy lại `setup.bat`**
trên máy đó.

## Sử dụng

Chạy **`run.bat`** để mở cửa sổ.

Thanh bên trái chọn chế độ **Phụ đề** hoặc **Văn bản**. Ngay dưới là **Quy trình**,
tức các bước của chế độ đang chọn; lúc chạy, bước đang làm sáng lên, bước xong có
dấu tích. Cuối thanh bên là hai trang cài đặt: **Nhận dạng giọng nói** (model,
card đồ hoạ) và **Mô hình AI** (Gemini hoặc LLM chạy trên máy, lời dặn cho AI).

Chọn thư mục chứa video rồi bấm **Tạo phụ đề** hoặc **Tạo tài liệu** ở thẻ Tiến độ.

Lần chạy đầu tiên còn phải tải model Whisper về (`large-v3` khoảng 3 GB), lưu vào
cache của máy nên những lần sau vào thẳng luôn.

### Thẻ Tiến độ

Vòng tròn bên phải cho biết tiến độ cả loạt, với số phần trăm lớn đọc được từ xa.
Bên dưới là video đang làm, thời gian đã chạy, **thời gian còn lại ước tính** và
giờ dự kiến xong. Vài phần trăm đầu app chưa đoán thời gian còn lại vì lúc đó ước
tính còn lệch nhiều.

Lúc không chạy, vòng tròn cho biết thư mục đang mở đã làm xong bao nhiêu phần.

### Xem trước

Phần dưới thẻ Tiến độ phát video của dòng đang chọn trong bảng, kèm phụ đề hiện trên
hình và danh sách câu bên dưới, để soát mà không phải mở file. Đang chạy mà chưa chọn
dòng nào thì nó hiện file vừa xong (trừ khi bạn đang phát một video khác).

- **Phát / dừng** bằng nút ▶ hoặc phím cách. Kéo thanh tua để nhảy tới đoạn bất kỳ.
- **Âm lượng**: kéo thanh cạnh biểu tượng loa, hoặc lăn chuột trên đó. Bấm biểu tượng
  loa (hoặc phím `m`) để tắt / bật tiếng. App nhớ mức âm lượng cho lần mở sau,
  khung nhỏ và cửa sổ Mở to dùng chung một mức.
- **Bấm vào một câu** trong danh sách thì video tua tới câu đó. Câu đang nói được tô
  sáng và danh sách tự cuộn theo.
- **Mở to** mở cửa sổ riêng co giãn được: video lớn bên trái, danh sách câu bên phải,
  phát tiếp từ chỗ đang xem. Chọn dòng khác trong bảng thì cửa sổ lớn đổi theo. Đóng
  cửa sổ (hoặc Esc) thì khung nhỏ đứng ở đúng chỗ vừa xem.
- **Chế độ Phụ đề**: có cả `.stt` (bản gốc) và `.srt` (bản dịch) thì chọn được
  **Cả hai** (trên hình hiện câu gốc ngay trên câu dịch; trong danh sách câu gốc in
  nhạt phía trên), **Gốc** hoặc **Dịch**. Muốn xem song song thì bật *Giữ bản nguyên
  ngữ .stt*, vì mặc định app xoá `.stt` sau khi dịch xong. Video chưa có phụ đề vẫn
  xem được, để thử trước khi chạy.
- **Chế độ Văn bản**: **Chép lời** (`.txt`) hoặc **Biên tập** (`.docx`). Video vẫn
  phát nhưng không có phụ đề, vì văn bản không có mốc giờ.

Chữ trong danh sách chỉ đọc, bôi đen và chép (Ctrl+C) được. Muốn sửa thì bấm **Mở file**.

Trình phát là libmpv (`bin\libmpv-2.dll`, tải về khoảng 30 MB), `setup.bat` tự tải.
Máy cài app từ trước thì chạy lại `setup.bat` một lần, hoặc bấm **Tải trình phát** hiện
ngay trong khung video. Thiếu trình phát thì app vẫn chạy, chỉ không xem video được.

### Bảng danh sách video

Ngay khi chọn thư mục, app quét và liệt kê từng video kèm **dung lượng** và **tình
trạng phụ đề**. Dòng tổng phía trên cho biết số video, tổng dung lượng, bao nhiêu
file đã có SRT và bao nhiêu còn thiếu.

Tích **"Chỉ hiện video chưa xong"** để ẩn bớt những file đã xong — tiện khi thư
mục có hàng trăm video làm dở.

Chấm màu đầu mỗi dòng là tình trạng chung: xám là chưa làm, vàng là đã nhận dạng
nhưng chờ dịch, xanh dương là đang chạy, xanh lá là xong, đỏ là lỗi. Chữ luôn
giữ màu đen cho dễ đọc; màu chỉ nằm ở chấm, và luôn có chữ đi kèm.

Bảng có **hai cột trạng thái** ứng với hai bước của quy trình, đổi theo thời gian
thực trong lúc chạy:

| Cột **Nguyên ngữ (.stt)** | Nghĩa |
|---|---|
| Chưa có | Chưa nhận dạng |
| Đang nhận dạng... | Whisper đang chạy |
| Xong · N khối | Vừa nhận ra N câu thoại |
| Đã có | Có sẵn từ lần chạy trước, sẽ không nhận dạng lại |
| Đã xoá / — | Đã dọn sau khi dịch xong, hoặc chưa từng có |
| Lỗi | Không nhận dạng được, xem lý do ở nhật ký |

| Cột **Phụ đề (.srt)** | Nghĩa |
|---|---|
| Chưa có | Chưa có bản cuối cùng |
| Đang dịch... | Đang gửi sang Gemini |
| Xong · N khối | Đã có bản cuối với N khối |
| Đã có | Đã xong từ trước, sẽ bỏ qua (trừ khi bật ghi đè) |
| Lỗi | Dịch không xong; bản .stt vẫn còn để chạy lại |

Nút **Quét lại** làm mới danh sách nếu bạn vừa thêm hay xoá file bên ngoài.

### Chọn video cần làm, và thứ tự làm

Mỗi dòng có **ô tích ở đầu**: bỏ tích video nào thì lần chạy này bỏ qua video đó.
Ô tích trên tiêu đề cột chọn hết hoặc bỏ hết. Dòng tóm tắt phía trên bảng ghi
"chọn N" khi bạn không chọn đủ cả danh sách.

App làm **đúng thứ tự đang hiện trong bảng**, từ trên xuống. Kéo dòng, hoặc dùng
nút **↑ Lên / ↓ Xuống**, để đưa video cần gấp lên đầu. Nút **Sắp lại theo tên**
trả về thứ tự mặc định. Gộp video cũng chỉ nối những video đang được tích.

### Kéo thả thư mục hoặc file vào cửa sổ

Kéo từ Explorer thả vào chỗ nào trong cửa sổ cũng được.

- **Thư mục**: app hỏi *Dùng thư mục này?*, đồng ý thì quét như khi bấm **Chọn…**.
- **Video, .txt, .docx**: app mở thư mục chứa chúng, chỉ tích những file vừa thả và
  đưa chúng lên đầu bảng (giữ thứ tự của bảng, vì Explorer thả file theo thứ tự lộn
  xộn). Nếu thư mục đó đang mở sẵn thì app hỏi thêm: **Thêm vào các file đang tích**
  hay **Chỉ làm N file này**.
- Toàn file .txt/.docx thì app chuyển sang chế độ Văn bản. Thả bản chép lời `.txt`,
  phụ đề `.srt`/`.stt` của một video thì app tích video đó.
- File ở nhiều thư mục con của cùng một thư mục: app mở thư mục cha và bật *Cả thư
  mục con*. File rải rác ở nhiều ổ, nhiều nơi không chung thư mục thì app báo không
  dùng được.
- File không phải video hay văn bản (ảnh, nhạc…) bị bỏ qua, có ghi vào nhật ký.

Đang chạy (nhận dạng, đọc chữ, dịch, biên tập, gộp video) thì app không nhận kéo
thả: con trỏ hiện dấu cấm. Chờ xong hoặc bấm **Dừng** trước.

Kéo thả cần thư viện `tkinterdnd2`. Máy đã cài từ trước thì chạy lại `setup.bat` một
lần; thiếu thư viện thì app vẫn chạy, chỉ không kéo thả được.

### Mở file kết quả

Chọn một dòng rồi bấm **Mở file** để mở kết quả của dòng đó (`.srt` ở chế độ Phụ
đề, `.docx` ở chế độ Văn bản), hoặc bấm đúp vào dòng. **Mở thư mục** mở Explorer
và chọn sẵn file đó; chưa chọn dòng nào thì mở thư mục đang làm.

### Bố cục

Mỗi chế độ chỉ có một thẻ tuỳ chọn ngắn phía trên bảng: ngôn ngữ nói và vài ô
tích. Những thứ ít khi đổi nằm ở trang cài đặt riêng, nên trang chính không phải
gập mở khung nào cho vừa màn hình. Ranh giới giữa bảng danh sách và nhật ký
**kéo được bằng chuột**.

Hai chế độ có ngôn ngữ riêng: phụ đề mặc định tiếng Trung, văn bản mặc định
tiếng Việt. Đổi chế độ thì bảng đổi luôn hai cột trạng thái cho đúng việc.

### Các tuỳ chọn

| Mục | Ý nghĩa |
|---|---|
| **Ngôn ngữ nói** | Nằm ở thẻ tuỳ chọn của từng chế độ, mỗi chế độ nhớ riêng. Chọn cố định chính xác hơn để máy tự đoán. Chọn sai thì Whisper bị ép nghe thành tiếng đó, bỏ sót câu và nghe sai chữ; app nghe thử 2 phút đầu mỗi video và cảnh báo trong nhật ký khi thấy video nói tiếng khác. |
| **Model** | `large-v3` chính xác nhất. `medium`/`small` nhanh hơn nhưng kém hơn rõ rệt với tiếng Trung. `distil-large-v3` nhanh gấp đôi nhưng **chỉ hiểu tiếng Anh**. Dưới ô ngôn ngữ có dòng gợi ý model hợp với ngôn ngữ đang chọn, chuyển màu cam khi bạn chọn model không phù hợp. |
| **Chữ Trung** | Ép kết quả về giản thể hoặc phồn thể. Whisper trả về lẫn lộn cả hai nên bước này khá cần. |
| **Compute type** | `float16` cho GPU. Nếu báo hết VRAM thì đổi sang `int8_float16`. |
| **Batch size** | Càng lớn càng nhanh nhưng càng tốn VRAM. 8 là vừa cho card 11 GB. |
| **Lọc khoảng lặng (VAD)** | Whisper nghe trọn âm thanh theo từng đoạn không quá 20 giây. Bộ lọc khoảng lặng chọn chỗ cắt vào quãng lặng để không cắt ngang câu, và đánh dấu đâu chắc chắn là lời nói; chỗ có lời mà Whisper bỏ sót thì được nghe lại. Tắt thì cắt đều mỗi 20 giây. Nên để bật. |
| **Nghe lại đoạn bị lọc** | Bộ lọc khoảng lặng hay tưởng lời thoại lẫn trong nhạc nền là nhạc. Ô này cho Whisper nghe cả những đoạn bộ lọc cho là không có lời, và chỉ giữ câu nó nghe chắc chắn: câu bịa kiểu "Thank you." giữa đoạn nhạc, "字幕由 Amara.org 社群提供" hay "哼哼哼" lặp đi lặp lại bị bỏ. Tắt thì bỏ qua hẳn những đoạn đó, nhanh hơn chút nhưng dễ hụt câu. Nên để bật. |
| **Tách giọng khỏi nhạc nền** | Mặc định tắt. Tách giọng người ra khỏi nhạc nền bằng model BS-RoFormer rồi mới cho Whisper nghe. Cần card NVIDIA và cài thêm thư viện, xem [Tách giọng khỏi nhạc nền](#tách-giọng-khỏi-nhạc-nền). |
| **Nhận người nói (giọng nam/nữ)** | Mặc định bật. Nghe xem câu nào do ai nói, giọng nam hay nữ, rồi báo cho AI dịch để chọn xưng hô. Cần cài thêm bằng `setup_gpu.bat`, xem [Nhận người nói](#nhận-người-nói). Chưa cài thì tự bỏ qua. |
| **Lưu cho trình phát (.speakers.json)** | Mặc định bật. Giữ file `<video>.speakers.json` cạnh phụ đề để trình phát (như MC3D Player) đọc phụ đề bằng giọng nam hay nữ. Tắt thì file chỉ dùng lúc dịch rồi bị xoá cùng `.stt`. |
| **Nhận dạng hết rồi mới dịch** | Mặc định tắt: nghe xong video nào thì dịch (hoặc biên tập) luôn video đó, Whisper nằm trên card suốt loạt. Bật thì nghe hết cả loạt trước, ghi .stt cho từng video, trả Whisper khỏi card, rồi mới dịch lần lượt. Nên bật khi dịch bằng LLM trên máy và card dưới 16 GB, xem [Card ít VRAM](#card-ít-vram-whisper-và-llm-cùng-chạy). |
| **Lọc câu rác** | Xoá những câu quảng cáo Whisper hay bịa ra ở đoạn im lặng. Nên để bật. |
| **Làm lại cả video đã xong** | Mặc định tắt, tức là video nào đã có phụ đề (hoặc .docx ở chế độ văn bản) thì bỏ qua. Nhờ vậy chạy lại giữa chừng không phải làm lại từ đầu. |
| **Thư mục model** | Nơi tải và lưu model. Để trống là dùng `models\` cạnh app. |

### Cách app nghe một video

Video có nhạc nền to (phim hoạt hình, cinematic game, phim ngắn) là chỗ Whisper dễ
hụt câu nhất. App nghe mỗi video như sau:

1. Bộ lọc khoảng lặng (VAD) đánh dấu những quãng nó nghe thấy tiếng người.
2. Whisper nghe **trọn** âm thanh, chia thành từng đoạn: đoạn có lời dài tối đa 20
   giây, cắt ở giữa quãng lặng để không cắt ngang câu; đoạn VAD cho là chỉ có nhạc cắt
   nhỏ 10 giây.
3. Câu nằm trong quãng VAD nghe thấy tiếng người thì giữ. Câu ở chỗ VAD không thấy gì
   phải qua bộ lọc câu bịa: bỏ câu Whisper nghe không chắc, câu rác kiểu "Thank you."
   giữa đoạn nhạc, câu lặp đi lặp lại.
4. Chỗ VAD nghe thấy tiếng người mà Whisper không ra chữ nào (từ 1,5 giây) thì được
   nghe lại riêng, không dùng câu mồi. Whisper thỉnh thoảng bỏ qua cả nửa đoạn, nhất
   là khi có câu mồi tiếng Trung, và lượt này vá lại.

VAD không vứt đi phần nào của âm thanh, nên **cứ để bật** cả *Lọc khoảng lặng* lẫn
*Nghe lại đoạn bị lọc*. Đo trên 7 video thử (cinematic, phim ngắn tiếng Trung, phim
Mỹ): bật VAD ra 3072 chữ, tắt VAD ra 2852 chữ. Phần mất khi tắt là lời thoại thật,
như cả đoạn mở đầu một phim ngắn, vì không còn ai chỉ chỗ cắt và chỗ cần nghe lại.
Tắt VAD chỉ đáng thử khi một video cụ thể vẫn hụt câu lúc bật.

### Tách giọng khỏi nhạc nền

Tuỳ chọn này không cài sẵn vì nặng: chạy **`setup_gpu.bat`** một lần (xem
[Cài thêm cho card NVIDIA](#cài-thêm-cho-card-nvidia)). Lần chạy đầu app tải tiếp model BS-RoFormer (khoảng 640 MB) vào `models\tach-nen\`. Đã có sẵn file
`model_bs_roformer_ep_317_sdr_12.9755.ckpt` (và `.yaml`) ở chỗ khác thì chép vào đó
cho khỏi tải lại.

Bật ô **Tách giọng khỏi nhạc nền** ở trang Nhận dạng giọng nói. Mỗi video được tách
giọng trước rồi Whisper nghe bản chỉ còn giọng người. Trên RTX 4090, video 5 phút tốn
thêm chừng 1 phút. Không có card NVIDIA thì chạy bằng CPU, chậm hơn rất nhiều.

Không phải video nào cũng nghe tốt hơn. Model này làm ra để tách giọng hát, nên nó giữ
cả tiếng hét, tiếng cười, và đôi khi làm méo lời thoại. Thử trước trên một video rồi so
với bản không tách. Chưa cài thư viện hay tách hỏng giữa chừng thì app báo một dòng
trong nhật ký rồi nhận dạng bản gốc như thường.

### Nhận người nói

Tiếng Anh và tiếng Trung không cho biết người nói là nam hay nữ, nên AI dịch hay mặc
định là nam: một cô gái tự xưng "anh", "Thank you." thành "Cảm ơn anh". Ô **Nhận
người nói (giọng nam/nữ)** ở trang Nhận dạng giọng nói sửa chuyện này:

- Sau khi nhận dạng xong mỗi video, app tách âm thanh thành các lượt nói bằng
  pyannote, rồi đo cao độ giọng của từng người để đoán nam hay nữ.
- Mỗi câu phụ đề được gắn nhãn `N1`, `N2`… theo thứ tự xuất hiện, kèm giới tính.
  Nhật ký ghi một dòng như `Người nói: 2 người (N1 nữ, N2 nam) · 8 giây`.
- Khi dịch, AI thấy ai nói câu nào và được dặn chọn đại từ hợp giới tính người nói
  lẫn người nghe. Nhãn tự động có thể sai ở đoạn có nhạc hoặc câu rất ngắn, nên AI
  được dặn tin lời thoại khi hai bên mâu thuẫn. Ô **Hướng dẫn dịch** vẫn được ưu tiên hơn.
- App còn đoán người đang được nói tới: người khác nói ngay trước hoặc ngay sau
  (cách nhau không quá 5 giây). Câu đó được gửi kèm `"nguoi_nghe": "N2 (nam)"` để AI
  gọi người nghe là "anh" hay "chị/cô" cho đúng. Ba người trở lên mà hai phía khác
  giới thì app không đoán.
- Khung Xem trước hiện nhãn mờ như `00:01 · N1 nữ` cạnh mốc giờ.
- Chọn "Dịch bản .stt có sẵn" cũng dùng nhãn: có file nhãn thì dùng lại, chưa có thì
  app tách audio từ video để nhận người nói rồi mới dịch.

Cài bằng **`setup_gpu.bat`** (xem [Cài thêm cho card NVIDIA](#cài-thêm-cho-card-nvidia)).
Lần chạy đầu app tải model khoảng 32 MB vào `models\nguoi-noi\`, không cần tài khoản
Hugging Face. Trên card 12 GB, mỗi giờ video tốn thêm chừng 1–2 phút và khoảng 1,6 GB
VRAM. Không có card NVIDIA thì chạy bằng CPU, chậm hơn. Chưa cài, hết VRAM hay lỗi gì
khác thì app chỉ ghi một dòng cảnh báo và dịch như thường, không có nhãn.

Muốn tắt hẳn thì bỏ ô này, hoặc thêm `--no-speakers` khi chạy dòng lệnh.

Model là bản sao [Tinigon/pyannote-diarization-community-1](https://huggingface.co/Tinigon/pyannote-diarization-community-1)
của [pyannote/speaker-diarization-community-1](https://huggingface.co/pyannote/speaker-diarization-community-1),
giấy phép CC-BY-4.0, công của nhóm [pyannote.audio](https://github.com/pyannote/pyannote-audio).

#### Chỉ nhận người nói cho phụ đề có sẵn

Phim đã có phụ đề rồi, chỉ thiếu file người nói cho trình phát: tích các phim đó trong
bảng rồi bấm **"Chỉ nhận người nói"** (dòng lệnh: `--speakers-only`). App không nghe lại,
không dịch, không cần API key và không sửa file phụ đề nào. Phụ đề được lấy theo thứ tự:

1. `phim.srt`, không có thì `phim.vi.srt`, rồi `phim.<ngôn ngữ khác>.srt`;
2. `phim.stt`;
3. phụ đề dạng chữ nhúng trong phim (SRT, ASS, WebVTT, mov_text): ưu tiên track tiếng
   Việt, không có thì track đầy đủ đầu tiên.

Lấy từ file thì ghi `phim.speakers.json`. Lấy từ track nhúng thì ghi
`phim.track2.vie.speakers.json` (track phụ đề thứ 2, tiếng Việt), đúng tên mà MC3D Player
tìm cho track đó. Phim đã có file người nói thì bỏ qua, trừ khi tích **Làm lại cả video đã
xong**. Phụ đề dạng hình (PGS của Blu-ray, VobSub của DVD) không dùng được.

#### Định dạng .speakers.json (cho trình phát)

Ô **Lưu cho trình phát** giữ file `<video>.speakers.json` cạnh `.srt` (ví dụ
`phim.mp4` thì có `phim.speakers.json`). Trình phát như MC3D Player đọc file này để
chọn giọng nam hay nữ khi đọc phụ đề, thậm chí mỗi người một giọng. Phiên bản 1:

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

- Mã hoá UTF-8 không BOM. Số thời gian tính bằng giây, làm tròn 2 chữ số sau dấu
  phẩy, đúng với mốc trong `.srt`.
- `gender` chỉ có ba giá trị `male`, `female`, `unknown`.
- `hz` là cao độ trung vị (số nguyên), hoặc `null` khi không đo được: trình phát phải
  chấp nhận `null`. `seconds` là tổng thời gian nói của người đó.
- `cues` xếp đúng thứ tự câu trong `.srt`: phần tử thứ i ứng với khối phụ đề thứ i.
  `speaker` là `null` khi không gán được người.
- Tên `N1`, `N2`… chỉ có nghĩa trong một video, đánh số theo thứ tự xuất hiện.
- `track` chỉ có khi câu lấy từ phụ đề nhúng, ví dụ
  `{"index": 2, "language": "vie", "codec": "subrip"}`: số thứ tự track phụ đề (đếm từ 1,
  tính cả track dạng hình), ngôn ngữ (`null` khi phim không ghi) và kiểu phụ đề.

Cách trình phát nên dùng:

- Ghép theo số thứ tự câu. Nếu số câu khác số khối trong `.srt`, hoặc `start` lệch
  quá 0,5 giây, thì ghép theo mốc thời gian: câu `.srt` lấy phần tử có khoảng thời
  gian chồng lên nhiều nhất.
- Không ghép được thì dùng giọng mặc định.
- Gặp `version` lớn hơn 1 thì vẫn đọc các trường đã biết, bỏ qua trường lạ. Sau này
  chỉ **thêm** trường, không đổi nghĩa trường cũ; muốn đổi nghĩa thì tăng `version`.

Người nghe (câu đang nói với ai) không nằm trong file: app tính lại từ thứ tự người
nói mỗi lần dịch. Trình phát cần thì tự suy theo cùng cách: người khác nói ngay
trước hoặc ngay sau, cách không quá 5 giây.

App giữ file này khớp với `.srt`: nhận dạng lại thì ghi đè, lần nào ra `.srt` mới mà
không nhận được người nói thì xoá file cũ. Video bị bỏ qua vì đã có phụ đề thì không
đụng tới.

### Model lưu ở đâu

Mặc định model nằm trong **`models\` ngay cạnh `run.bat`**, nên chép cả thư mục app
sang máy khác là dùng được luôn, không phải tải lại 3 GB.

`large-v3` nặng khoảng **3,1 GB**, tải một lần rồi thôi.

Nếu máy đã có sẵn model Whisper do phần mềm khác tải về, trỏ ô *Thư mục model* vào
cache chung của HuggingFace để dùng lại thay vì tải trùng:

```
C:\Users\<tên>\.cache\huggingface\hub
```

## Đọc phụ đề in sẵn trên hình (OCR)

Nhiều video (phim ngắn Douyin, phim Trung) đã in sẵn phụ đề lên hình. Đọc thẳng
chữ đó chính xác hơn hẳn nghe tiếng: đúng từng chữ, không bị nhạc nền lấn, không
bịa câu. Ở chế độ Phụ đề, chọn **Lấy chữ từ: Chữ in trên hình (OCR)**.

1. Bấm **Chọn vùng phụ đề...** Hộp thoại mở một khung hình của video đầu tiên đang
   tích trong bảng. Kéo thanh trượt tới đoạn đang có phụ đề, rồi kéo chuột khoanh
   vùng phụ đề: vừa đủ ôm cả hai dòng, đừng lấn vào chữ khác trên hình.
2. Bấm **Thử đọc vùng này** để xem app đọc ra gì ở khung hình đó, rồi **Dùng vùng
   này**. Vùng lưu theo tỉ lệ khung hình nên dùng chung được cho cả thư mục, kể cả
   khi các video khác độ phân giải.
3. Chọn **Ngôn ngữ nói** đúng thứ tiếng của phụ đề rồi chạy như bình thường. Có tích
   Dịch sang tiếng Việt thì dịch luôn, bằng Gemini hoặc LLM trên máy.

App đọc 2 khung mỗi giây bằng [RapidOCR](https://github.com/RapidAI/RapidOCR) (model
PP-OCRv6), gộp các khung liền nhau cùng chữ thành một câu. Mốc thời gian chính xác
tới nửa giây. Video 4 phút 40 giây ở 4K:

| Chạy bằng | Thời gian |
|---|---|
| CPU (sau `setup.bat`) | khoảng 80 giây |
| GPU RTX 4090 (sau `setup_gpu.bat`) | khoảng 20 giây, cộng 7 giây khởi động một lần cho cả loạt |

App tự dùng GPU khi đã chạy `setup_gpu.bat`, nhật ký ghi rõ đang đọc bằng gì. GPU
hỏng giữa chừng (driver cũ, thiếu thư viện) thì app báo một dòng rồi đọc bằng CPU.
Với GPU, phần chậm nhất còn lại là ffmpeg giải mã video, chứ không phải đọc chữ.

Những thứ được lọc tự động:

- **Dòng khác thứ tiếng.** Chỉ giữ dòng đúng Ngôn ngữ nói. Phụ đề Trung kèm dòng tiếng
  Anh, Bồ Đào Nha hay tiếng Nhật bên dưới thì chỉ dòng Trung được lấy.
- **Chữ trên cảnh nền.** Biển hiệu, chữ to của tiêu đề có cỡ khác hẳn phụ đề nên bị bỏ.
  Chữ chỉ lóe lên một khung (dưới 1 giây) cũng bị bỏ.
- **Lỗi đọc lặt vặt.** Hai khung đọc hơi khác nhau ("姐，好像到" và "姐，好像到了")
  vẫn được tính là một câu, lấy bản đọc được nhiều lần nhất. Dấu gạch "——" bị đọc
  thành "一一" ở cuối câu được sửa lại.

Đã thử với chữ Trung, Anh, Nhật. Model PP-OCRv6 có hỗ trợ tiếng Việt nhưng chưa thử.

## Dịch sang tiếng Việt bằng Gemini

Ở chế độ Phụ đề, tích **"Dịch sang tiếng Việt"**, dán API key ở trang Mô hình AI rồi chạy như bình thường.
Không muốn dùng Gemini thì xem [LLM chạy trên máy](#llm-chạy-trên-máy-lm-studio-ollama).

Kết quả cuối cùng là **một file `.srt` tiếng Việt duy nhất**:

```
EP01.mp4
EP01.srt        <- tiếng Việt, đây là file trình phát sẽ dùng
```

Câu nói bằng thứ tiếng khác ngôn ngữ chính (một câu tiếng Nhật trong phim Trung chẳng hạn)
cũng được dịch sang tiếng Việt. Câu tiếng Nhật giữ nguyên chữ Hán gốc, không bị đổi
sang giản thể hay phồn thể. Chỉ những dòng toàn tiếng hô, tiếng cảm thán hay ký hiệu
mới được để nguyên.

Nếu dịch hỏng giữa chừng, bản nguyên ngữ `EP01.stt` vẫn nằm đó. Chạy lại là app
dịch tiếp từ đó, **không nhận dạng lại từ đầu** — bước tốn thời gian nhất được
giữ nguyên. Bấm **"Dịch các .stt đã có"** nếu chỉ muốn làm lại riêng phần dịch.

Tích **"Giữ bản nguyên ngữ .stt"** nếu bạn muốn đối chiếu với bản gốc.

### Lấy API key

Tạo miễn phí tại [aistudio.google.com/apikey](https://aistudio.google.com/apikey).

### Nhiều key và cơ chế xoay vòng

Dán **mỗi dòng một key**. Khi một key báo hết hạn mức, app tự chuyển sang key kế tiếp
và cho key đó nghỉ một phút rồi mới dùng lại. Key sai hoặc bị thu hồi thì loại hẳn
khỏi vòng quay ngay lần đầu.

> **Quan trọng:** Google tính hạn mức theo **project**, không theo từng API key.
> Nhiều key tạo trong cùng một project vẫn dùng chung một quota, xoay vòng sẽ không
> tăng thêm được gì. Muốn có tác dụng thật, mỗi key phải thuộc một project khác nhau
> (hoặc một tài khoản Google khác nhau).

Nút **"Kiểm tra key"** hỏi thẳng Google xem từng key còn sống không.

Key hiển thị ở dạng che (`AIza••••••••1R1s`), bấm **"Hiện key"** mới thấy đầy đủ.
Nhờ vậy chụp màn hình gửi cho người khác không bị lộ key.

### Chọn model

Danh sách trong dropdown ban đầu chỉ là gợi ý — Google thêm bớt model liên tục nên
danh sách cố định luôn lạc hậu. Bấm **"Lấy danh sách"** để hỏi thẳng API xem tài
khoản của bạn dùng được những model nào.

App tự lọc bỏ những model không dịch chữ được (nhúng vector, sinh ảnh, sinh video,
đọc giọng nói) và xếp model ổn định lên trước bản preview. Nếu model đang chọn
không có trong danh sách thật, app tự đổi sang model đầu tiên và báo trong nhật ký.

### Dặn cách xưng hô

Ô **Hướng dẫn dịch** là chỗ đáng bỏ công nhất. Tiếng Trung và tiếng Anh không phân
biệt vai vế, nên máy dịch phải tự đoán xưng hô — và đoán sai thì cả bộ phim nghe
lạc giọng. Dặn trước một câu là khác hẳn:

```
Bối cảnh cổ trang. Dùng lối xưng hô cổ: 'ta - ngươi', 'tại hạ', 'các hạ',
'muội', 'huynh'. Giữ nguyên các chức danh như hoàng thượng, công tử, tiểu thư.
```

Dropdown bên phải có sẵn vài mẫu: phim hiện đại (anh/em), phim cổ trang (ta/ngươi),
phim gia đình, tài liệu thuyết minh. Chọn mẫu rồi sửa lại cho hợp phim của bạn.

Hướng dẫn này được đánh dấu là **ưu tiên cao** trong lời nhắc, nên Gemini sẽ theo nó
thay vì thói quen dịch mặc định. Các quy tắc giữ nguyên số dòng và mốc thời gian
vẫn được áp dụng đầy đủ.

Bật [Nhận người nói](#nhận-người-nói) thì AI còn biết câu nào do nam hay nữ nói, nên
ít phải dặn chuyện ai xưng gì. Hướng dẫn ở ô này vẫn thắng khi hai bên khác nhau.

### Mốc thời gian có bị lệch không

Không. App gửi từng lô phụ đề kèm số thứ tự và bắt Gemini trả về JSON đúng theo số
thứ tự đó, nên số khối và mốc thời gian giữ nguyên tuyệt đối. Dòng nào Gemini bỏ sót
thì giữ nguyên bản gốc chứ không làm xô lệch những dòng còn lại.

### Nơi lưu API key

Key được lưu cùng các thiết lập khác trong `%APPDATA%\VideoOCR\settings.json`, dạng
văn bản thường, không mã hoá. File nằm ngoài thư mục app nên không lọt vào git, nhưng
nếu máy dùng chung với người khác thì bạn nên cân nhắc.

Nhật ký chỉ hiện 4 ký tự cuối của key (`key #1 (...aB3k)`), không bao giờ ghi cả key
ra màn hình.

## Văn bản: chép lời thành tài liệu Word

Chọn **Văn bản** ở thanh bên, dán API key Gemini ở trang **Mô hình AI** (hoặc chọn
LLM chạy trên máy), rồi bấm
**Tạo tài liệu**. Mỗi video ra hai file nằm cạnh nó:

```
bai-giang.mp4
bai-giang.txt     <- bản chép lời thô, mỗi dòng một câu, đúng như máy nghe được
bai-giang.docx    <- bản đã biên tập, trình bày sẵn để đọc và in
```

Bảng danh sách có hai cột **Bản thô .txt** và **Tài liệu .docx**. Chấm vàng là đã
có `.txt`, chỉ còn chờ bước AI.

### AI làm gì và không làm gì

AI chỉ **sửa chính tả, dấu thanh, từ nghe nhầm, thêm dấu câu và chia đoạn**. Nó
không được thêm ý, không tóm lược, không viết lại theo giọng khác.

Lời dặn thôi thì chưa đủ, vì model ngôn ngữ rất hay "làm đẹp" quá tay. Nên mỗi
phần AI trả về đều được **máy đo lại so với bản gốc**: so từng chữ sau khi bỏ dấu
(để sửa dấu thanh không bị tính là thêm chữ). Nếu AI thêm quá 15% chữ mới hoặc bỏ
quá 20% chữ gốc, app gửi lại một lần với lời dặn gắt hơn. Vẫn hỏng thì phần đó
**giữ nguyên bản chép lời**, và nhật ký ghi rõ. Thà đọc hơi thô còn hơn đọc phải
câu AI bịa.

Trên video mẫu 6 phút 45 giây, bản biên tập chỉ lệch khoảng 1% số chữ so với bản
gốc. Các lỗi kiểu "xin lễ" được sửa thành "sính lễ", "trả chất" thành "trả góp",
"rút cạt" thành "rút cạn".

### File .docx trông thế nào

Mặc định trình bày theo lối bài tạp chí. Bỏ tích **Dàn trang kiểu tạp chí** thì
ra bản đơn giản (chữ to hơn, không câu trích, không chia mục). Cả hai kiểu đều
một cột.

Ở bước 4, sau khi sửa chính tả, AI đọc lại cả bài để **dàn trang**: chia bài thành
vài mục theo chủ đề và đặt cho mỗi mục một tiêu đề ngắn, rồi chọn câu trích. Chữ
trong bài không đổi; tiêu đề mục là chữ duy nhất AI tự viết trong phần thân. Dàn
trang hỏng thì vẫn ra file kiểu tạp chí, chỉ là không chia mục.

**Gửi AI ít lượt nhất.** Bài ngắn (gọn trong một lần gửi: chừng 6000 ký tự với
Gemini lẫn LLM trên máy) chỉ tốn **một lượt** cho cả biên tập, tóm tắt
và dàn trang. Bài dài thì biên tập từng phần, rồi **một lượt chung** cho tóm tắt
và dàn trang. Kiểm tra độ trung thành vẫn chạy như cũ: lượt gộp mà AI sửa quá tay
hay trả lời cụt thì app tự quay về gửi riêng từng việc.

- Trang đầu chỉ có tít lớn và một đường kẻ mảnh, không dòng nguồn hay ghi chú
  nào khác.
- Phần thân **một cột**, chữ Georgia, căn đều hai bên. Không đoạn nào thụt đầu
  dòng; các đoạn cách nhau một khoảng trống, nên mép trái luôn thẳng hàng.
- **Tiêu đề mục** chen giữa bài, hiện trong khung Navigation của Word.
- Giữa bài có 1–2 **câu trích in to**, thụt vào hai bên, kẻ một vạch dưới. Câu trích do AI chọn nhưng phải là
  **nguyên văn** một câu trong bài: app so lại từng chữ, sai một chữ là bỏ (chỉ
  bỏ qua dấu câu và hoa thường, rồi in đúng đoạn chữ lấy từ bài).
  Câu trích được đặt cách xa đoạn chứa nó, để người đọc không gặp cùng một câu
  hai lần liền.
- Chân trang có tên bài bên trái, số trang bên phải.
- **Trang cuối là Tóm tắt ý chính**: một đoạn tổng quan và 3–8 ý chính đánh số
  theo thứ tự xuất hiện. Bỏ tích *Thêm trang tóm tắt ý chính* nếu không cần.
- Tiêu đề do AI đặt theo nội dung (tên file video thường là một dãy số). Tắt
  tóm tắt thì tiêu đề lấy từ tên file.
- **Đọc được trên điện thoại.** Trình xem trên điện thoại (Xem nhanh của iPhone,
  app đọc sách) chỉ hiểu một phần định dạng Word, nên file tránh những thứ nó
  làm hỏng: chữ hoa thả (chữ cái đầu đứng riêng một dòng), đường kẻ phía trên
  hay bên trái đoạn (mất hẳn), nền tô màu, thụt treo kèm tab (lệch dòng). Font
  Georgia và Arial có sẵn cả trên Windows lẫn iPhone, đủ dấu tiếng Việt, nên hai
  nơi hiện giống nhau thay vì bị đổi sang Times.
- Tiêu đề và đề mục dùng kiểu Heading của Word, nên khung Navigation và mục lục
  tự động nhận ra.
- Word **không gạch chân xanh đỏ**: tài liệu đánh dấu tiếng Việt và tắt hiển
  thị lỗi chính tả, ngữ pháp, vì bộ kiểm của Word hay bắt nhầm tên riêng và chữ
  nước ngoài trong lời nói. Muốn kiểm lại thì vào File > Options > Proofing.

### Sửa tay rồi làm lại

Nếu thấy chỗ nào máy nghe sai, sửa thẳng trong file `.txt` rồi bấm **Biên tập lại
từ .txt**. App không nhận dạng lại mà chỉ chạy lại bước AI và ghi đè `.docx`.

Ô **Biên tập văn bản** ở trang Mô hình AI là chỗ ghi tên riêng, thuật ngữ hay bị
nghe sai (mỗi dòng một mục). AI sẽ theo đó mà viết cho đúng.

Nếu bước AI hỏng giữa chừng (hết hạn mức, mất mạng), file `.txt` vẫn còn. Chạy lại
là app biên tập tiếp mà không nhận dạng lại.

### Làm từ file .txt hoặc .docx có sẵn

Ở chế độ Văn bản, file `.txt` và `.docx` **không có video đi kèm** cũng hiện trong
bảng, xếp sau các video. Chúng bỏ hẳn bước nhận dạng giọng nói:

- **`.txt`**: coi như bản chép lời, AI biên tập, tóm tắt và dàn trang rồi ghi
  `.docx` cùng tên. Đọc được cả file lưu bằng UTF-16 hay bảng mã Windows tiếng
  Việt; cả bài dồn vào một dòng cũng được, app tự cắt ở dấu chấm.
- **`.docx`**: coi như đã biên tập xong, nên chữ trong bài giữ nguyên. AI chỉ
  **tóm tắt và dàn trang lại**, ghi ra `tên (dàn trang).docx` cạnh bản gốc; bản
  gốc không bị đè. Đề mục, câu trích và trang tóm tắt cũ (nếu file do app này
  làm) được bỏ đi để làm lại cho chuẩn.

Những file này **mặc định chưa tích**, vì thư mục có thể lẫn tài liệu khác không
liên quan; tích những file cần làm rồi bấm **Tạo tài liệu**. Không tính các file
`.txt`/`.docx` cạnh video (đó là kết quả của chính video ấy), `.docx` có `.txt`
cùng tên, và các bản `(dàn trang)`. Chạy bằng dòng lệnh thì vẫn chỉ lấy video.

### Vì sao không dùng câu mồi cho tiếng Việt

Lúc thử với video mẫu, đưa một câu mồi kiểu "Đây là bài nói tiếng Việt, có dấu câu"
khiến Whisper **đọc lặp lại chính câu mồi đó và đè lên lời thật**, mất trắng gần
một phút nội dung. Bỏ câu mồi thì bản chép lời đủ và vẫn có dấu câu. Câu rác
"Hãy subscribe cho kênh Ghiền Mì Gõ…" mà Whisper hay chèn vào đoạn nhạc nền cũng
được lọc bỏ.

## LLM chạy trên máy (LM Studio, Ollama)

Thay vì Gemini, phần dịch phụ đề và biên tập văn bản có thể chạy bằng model ngay
trên máy: không cần API key, không tốn hạn mức, chữ không rời khỏi máy.

1. Cài [LM Studio](https://lmstudio.ai), tải một model chat (ví dụ Gemma hoặc Qwen).
2. Trong LM Studio vào **Developer**, bật **Start Server** (mặc định cổng 1234).
3. Trong app, trang **Mô hình AI**, chọn **Trên máy: LM Studio, Ollama**. Bấm
   **Kiểm tra kết nối**, rồi **Lấy danh sách** để chọn model. Để trống ô model thì
   dùng model đang nạp; LM Studio tự nạp model được chọn nếu nó chưa nạp.

Ollama cũng dùng được: đổi địa chỉ thành `http://localhost:11434/v1`. Máy chủ nào có
API kiểu OpenAI (`/v1/chat/completions`) như llama.cpp server, vLLM cũng được.

Cần biết trước:

- **Chậm hơn Gemini nhiều.** Biên tập gửi mỗi lần khoảng 6.000 chữ cái như
  Gemini, nên video ngắn chỉ tốn một lượt cho cả biên tập, tóm tắt và dàn trang;
  dịch phụ đề gửi 50 dòng một lần. Lượt đó cần chừng 8.000 token ngữ cảnh: nếu
  model nạp với *Context Length* nhỏ hơn (LM Studio có khi để mặc định 4096), máy
  chủ báo tràn và app tự chia đôi gửi lại - vẫn xong nhưng chậm hơn. Đặt Context
  Length từ 8192 trở lên khi nạp model để khỏi phải chia.
- **Model nhỏ biên tập tiếng Việt kém hơn.** App vẫn đo lại từng đoạn như với
  Gemini: phần nào AI thêm hay bớt quá nhiều chữ thì giữ nguyên bản chép lời. Model
  càng nhỏ thì càng nhiều phần phải giữ nguyên.
- Whisper và LLM cùng dùng card đồ hoạ. Card ít VRAM thì bật **Nhận dạng hết rồi
  mới dịch**, xem mục dưới.

Model "biết suy nghĩ" (Gemma 4, Qwen 3…) mặc định nghĩ rất lâu trước khi trả lời:
với một đoạn văn vài nghìn chữ, phần nghĩ ngốn hết ngữ cảnh và câu trả lời bị cắt
mãi. App gửi kèm `reasoning_effort: "none"` để tắt phần này (LM Studio hiểu tham số
đó). Thử trên video mẫu với `google/gemma-4-26b-a4b`: biên tập, tóm tắt và dàn
trang mất khoảng 2,5 phút trên RTX 4090.

Kết quả JSON được ép theo schema (`response_format: json_schema`). Máy chủ nào
không hỗ trợ thì app gửi lại kiểu thường kèm lời dặn chỉ trả JSON.

### Card ít VRAM: Whisper và LLM cùng chạy

Mặc định app nghe xong một video là dịch luôn video đó, nên Whisper `large-v3`
(khoảng 4,3 GB) nằm trên card suốt loạt. Card 12 GB mà nạp thêm Gemma 12B Q4
(khoảng 7–8 GB cộng ngữ cảnh) thì tràn: LM Studio đẩy bớt lớp sang RAM và dịch
chậm đi vài lần.

Bật **Nhận dạng hết rồi mới dịch** ở trang Nhận dạng giọng nói (dòng lệnh:
`--ai-after-all`). App chạy hai đợt:

1. Nghe hết các video được chọn, ghi `.stt` cho từng video. Cột Phụ đề hiện
   *Chờ dịch…*.
2. Trả Whisper (hoặc model OCR) khỏi card, rồi dịch lần lượt từng `.stt` ra `.srt`.

Đo trên RTX 4090: giữ Whisper thì card dùng 12.089 MiB, trả xong còn 8.185 MiB,
tức trả lại khoảng 3,9 GB cho LLM. Chế độ Văn bản cũng vậy: chép lời hết rồi mới
biên tập.

Bấm Dừng giữa đợt một thì các `.stt` đã nghe vẫn còn: lần sau bật lại, app dịch
tiếp từ đó mà không nghe lại. Không bật dịch thì ô này không có tác dụng gì.

Thêm cho card 12 GB: đặt *Context Length* 8192 khi nạp model trong LM Studio (đủ
cho một lượt dịch, ngữ cảnh lớn hơn chỉ tốn VRAM), kéo *GPU Offload* lên tối đa,
và nếu vẫn thiếu thì đổi Compute type của Whisper sang `int8_float16`.

## Gộp video

Bấm **"Gộp video..."** để nối toàn bộ video trong danh sách thành một file, theo
đúng thứ tự đang hiện trong bảng. Tiện khi bạn tải về hàng chục clip ngắn của cùng
một tập phim.

**Thứ tự nối theo tên file, có đọc số ra số** — `Tập 2` đứng trước `Tập 10`, không
phải kiểu sắp xếp từ điển cho `Tập 10` chen lên trước `Tập 2`. Nhìn bảng danh sách
là thấy đúng thứ tự sẽ nối; muốn đổi thì đổi tên file.

App tự dò thông số trước khi làm:

- **Cùng codec và độ phân giải** → nối thẳng, không giải mã lại. Nhanh gần bằng
  tốc độ chép file và **chất lượng giữ nguyên tuyệt đối**. Clip tải từ cùng một
  nguồn hầu như luôn rơi vào trường hợp này.
- **Khác nhau** → phải mã hoá lại, mỗi clip được co giãn về cùng khung hình. Chậm
  hơn nhiều và chất lượng giảm đôi chút. App báo rõ lý do trước khi bạn đồng ý.

File kết quả mặc định nằm ở **thư mục cha**, đặt tên theo thư mục nguồn — để nó
không lọt vào danh sách video cần làm phụ đề. Bạn đổi được chỗ lưu trong hộp thoại.

Bấm **Dừng** giữa chừng thì không để lại file video hỏng nào.

## Chạy bằng dòng lệnh

```bat
videoocr.bat "D:\Phim"                                  REM dùng lại lựa chọn lần trước
videoocr.bat "D:\Phim" --language zh --chinese s        REM tiếng Trung, ra giản thể
videoocr.bat "D:\Phim" --language en --model distil-large-v3
videoocr.bat "D:\Phim" --auto-language --overwrite
videoocr.bat "D:\Phim" --compute-type int8_float16 --batch-size 4
videoocr.bat "D:\Phim" --no-gap-fill               REM bỏ qua đoạn bộ lọc cho là chỉ có nhạc
videoocr.bat "D:\Phim" --no-vad                    REM tắt lọc khoảng lặng, cắt đều mỗi 20 giây
videoocr.bat "D:\Phim" --separate-vocals           REM tách giọng khỏi nhạc nền trước
videoocr.bat "D:\Phim" --translate --no-speakers   REM không nhận người nói
videoocr.bat "D:\Phim" --translate --no-speaker-file   REM nhận người nói nhưng không giữ .speakers.json
videoocr.bat "D:\Phim" --translate --ai local --ai-after-all   REM nghe hết rồi mới dịch

REM Phim đã có phụ đề: chỉ nhận người nói, ghi .speakers.json
videoocr.bat "D:\Phim" --speakers-only

REM Đọc phụ đề in sẵn trên hình; vùng là trái,trên,rộng,cao theo tỉ lệ khung hình
videoocr.bat "D:\Phim" --ocr --ocr-region 0.05,0.75,0.9,0.22 --translate

REM Dịch tiếng Việt, nhiều key thì lặp lại --gemini-key
videoocr.bat "D:\Phim" --translate --gemini-key AIza... --gemini-key AIza...

REM Chỉ dịch các .srt đã có, không nhận dạng lại
videoocr.bat "D:\Phim" --translate-only --gemini-key AIza...

REM Văn bản: chép lời tiếng Việt, AI biên tập, xuất .docx có trang tóm tắt
videoocr.bat "D:\Bai giang" --docx --gemini-key AIza...
videoocr.bat "D:\Bai giang" --docx --no-summary
videoocr.bat "D:\Bai giang" --docx --plain          REM bản đơn giản, không dàn trang tạp chí
videoocr.bat "D:\Bai giang" --docx-from-txt        REM biên tập lại từ .txt đã sửa tay

REM Dùng LLM trên máy (LM Studio) thay cho Gemini
videoocr.bat "D:\Bai giang" --docx --ai local
videoocr.bat "D:\Phim" --translate --local-model qwen3-14b
videoocr.bat "D:\Phim" --translate --local-url http://localhost:11434/v1 --local-model llama3
```

`videoocr.bat --help` để xem toàn bộ tham số.

---

## Cấu hình máy và tốc độ

Thiết kế nhắm tới máy **i5 thế hệ 10, RAM 32 GB, RTX 2080 Ti 11 GB**.

`large-v3` ở `float16` chiếm khoảng **4,5–5 GB VRAM**, thừa chỗ trong 11 GB. Tốc độ
thực tế nhanh hơn thời lượng video khoảng **5–8 lần**, tức video 1 tiếng mất chừng
8–12 phút.

Cần **driver NVIDIA từ 525 trở lên** để dùng CUDA 12. Driver cũ hơn thì app vẫn
chạy nhưng phải quay về CPU và chậm hơn rất nhiều — lúc đó nó sẽ báo rõ trong nhật ký.

## Gặp sự cố

**Báo hết VRAM (out of memory).** Đổi Compute type sang `int8_float16` để model tụt
xuống còn khoảng 2,5 GB, hoặc giảm Batch size xuống 4, hoặc đóng bớt game/phần mềm
dựng phim đang chiếm card.

**Chạy rất chậm, nhật ký ghi `cpu`.** Card không được nhận. Kiểm tra `nvidia-smi`
chạy được không, và cập nhật driver lên bản mới.

**Phụ đề tiếng Trung ra phồn thể trong khi muốn giản thể.** Đặt Chữ Trung (trang Nhận dạng giọng nói) là
*Giản thể*. Phần chuyển đổi chạy sau khi nhận dạng nên chắc chắn đồng nhất cả file.

**Phụ đề có những câu lạ kiểu "请不吝点赞订阅转发打赏".** Đó là câu rác Whisper học từ
phụ đề YouTube. Bật *Lọc câu rác* và *Lọc khoảng lặng*.

**Phụ đề thiếu câu, nhất là đoạn có nhạc nền.** Kiểm tra theo thứ tự:

1. *Ngôn ngữ nói* có đúng không. Chọn sai là nguyên nhân hụt câu hay gặp nhất; nhật ký
   có dòng cảnh báo khi video nghe như tiếng khác.
2. *Lọc khoảng lặng* và *Nghe lại đoạn bị lọc* (trang Nhận dạng giọng nói) đều bật.
   Xem [Cách app nghe một video](#cách-app-nghe-một-video).
3. Vẫn hụt thì thử *Tách giọng khỏi nhạc nền*, hoặc thử tắt *Lọc khoảng lặng* cho
   riêng video đó.

Chạy lại với ô *Làm lại cả video đã xong* được tích. Phụ đề làm bằng bản cũ (trước
tháng 12/2026) hay bị vụn thành khối một chữ kiểu "Once" / "upon a time"; chạy lại là
hết.

**Phụ đề tiếng Trung dính liền, không có dấu câu.** Chọn *Ngôn ngữ nói* là tiếng Trung
thay vì tự phát hiện. Khi đó app mới dùng câu mồi `以下是普通话的句子。` buộc Whisper
chấm câu, và bộ cắt dòng dựa vào dấu câu để ngắt.

**OCR báo "Không đọc được dòng phụ đề nào".** Vùng khoanh chưa trúng phụ đề, hoặc
Ngôn ngữ nói không khớp chữ trên hình (chọn tiếng Anh cho phụ đề Trung chẳng hạn).
Mở lại Chọn vùng phụ đề, bấm Thử đọc vùng này ở một khung có phụ đề để kiểm tra.

**Một video bị lỗi.** Loạt vẫn chạy tiếp, video lỗi được ghi vào nhật ký và bỏ qua.
Chạy lại lần nữa thì chỉ những video còn thiếu phụ đề mới được xử lý.

**Lỗi `WinError 32 - file đang được tiến trình khác sử dụng`.** App ghi phụ đề ra
file `.srt.part` rồi mới đổi tên thành `.srt`. Trên Windows, phần mềm diệt virus
quét file ngay khi nó vừa ghi xong và giữ khoá trong tích tắc — rơi đúng khoảnh
khắc đó thì bước đổi tên hỏng.

App tự thử lại nhiều nhịp trong khoảng 6 giây, và nếu vẫn không được thì ghi thẳng
vào file đích thay vì bỏ cuộc. Ngoài ra mỗi lần chạy nó còn tự tìm các file `.part`
còn sót từ lần trước và đổi tên lại giúp bạn, nên công nhận dạng không bị mất.

Nếu vẫn gặp thường xuyên, thêm thư mục video vào danh sách loại trừ của Windows
Security (Virus & threat protection → Manage settings → Exclusions) sẽ dứt điểm.

---

## Cấu trúc mã nguồn

```
videoocr/
  config.py       Cấu hình, danh sách ngôn ngữ/model, lưu lựa chọn người dùng
  scanner.py      Quét thư mục, quyết định video và file văn bản nào cần làm
  audio.py        Gọi ffmpeg tách audio ra WAV 16kHz mono
  gpu.py          Dò card, driver, nạp DLL CUDA; đổi onnxruntime sang bản GPU
  transcriber.py  Bọc faster-whisper: chia đoạn theo quãng lặng, lọc câu bịa, nghe lại chỗ sót
  separator.py    Tách giọng khỏi nhạc nền (audio-separator, tuỳ chọn)
  speakers.py     Nhận người nói (pyannote) và giọng nam/nữ, ghi .speakers.json
  ocr.py          Đọc phụ đề in trên hình bằng RapidOCR (CPU hoặc GPU), gộp khung thành câu
  region_picker.py Hộp thoại khoanh vùng phụ đề trên khung hình
  dropping.py     Kéo thả thư mục, file từ Explorer vào cửa sổ
  preview.py      Khung Xem trước: phát video, bản gốc, bản dịch, bản chép lời
  player.py       Nhúng libmpv vào cửa sổ, tải libmpv-2.dll về bin\
  subtitle.py     Cắt dòng (riêng cho CJK và Latin), dựng nội dung SRT
  cleaner.py      Lọc câu rác và khối lặp
  chinese.py      Chuyển giản thể <-> phồn thể bằng OpenCC
  pipeline.py     Điều phối toàn bộ, phát sự kiện tiến trình
  translator.py   Gọi Gemini (xoay vòng API key) và dịch phụ đề tiếng Việt
  transcript.py   Nối khối phụ đề thành từng câu cho file .txt
  localllm.py     Gọi LLM trên máy (LM Studio, Ollama) qua API kiểu OpenAI
  editor.py       Nhờ AI biên tập, đo độ trung thành, tóm tắt ý chính
  document.py     Dựng file .docx bằng python-docx, đọc lại .docx có sẵn
  merger.py       Gộp nhiều video thành một file bằng ffmpeg
  theme.py        Bảng màu, font, kiểu widget
  gui.py          Cửa sổ tkinter
  cli.py          Giao diện dòng lệnh
```

GUI và CLI dùng chung `pipeline.run()`, nên sửa logic ở một nơi là cả hai cùng đổi.

## Chạy test

```bat
.venv\Scripts\python.exe -m pytest tests -q
```

Toàn bộ test chạy được mà không cần GPU, không cần ffmpeg và không gọi API thật —
phần nhận dạng, phần dịch và phần biên tập đều được thay bằng bản giả, nên chạy
test không tốn hạn mức API.
