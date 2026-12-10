# Trình bày: Chức năng "Gợi ý đăng sản phẩm" của VietCraft

> Bản nói cho người nghe không chuyên kỹ thuật. Mỗi phần là một ý (có thể làm thành 1 slide).
> Bản kỹ thuật chi tiết: [F42_TRO_LY_NIEM_YET_AI.md](F42_TRO_LY_NIEM_YET_AI.md).

---

## 1. Nói gọn trong một câu

**Seller chỉ cần tải ảnh và gõ tên sản phẩm, hệ thống gợi ý sẵn tên bài đăng, giá bán hợp lý, thẻ tag và mô tả.
Seller chọn cái mình thích rồi bấm áp dụng.**

---

## 2. Vấn đề cần giải quyết

Khi đăng một sản phẩm mới, seller thường gặp 4 khó khăn:

| Khó khăn | Hậu quả |
|---|---|
| Không biết nên **bán giá bao nhiêu** | Đặt rẻ quá thì lỗ, đắt quá thì không ai mua |
| Viết **tên sản phẩm** lủng củng, nhồi chữ "giá rẻ, freeship, hot" | Người mua khó tìm thấy |
| Không biết gắn **thẻ tag** gì | Sản phẩm ít xuất hiện khi người mua tìm kiếm |
| Phải tự gõ tay **tên, danh mục, màu sắc** | Mất thời gian, dễ chọn sai danh mục |

---

## 3. Chức năng làm được gì

1. **Nhìn ảnh, đoán sản phẩm.** Seller tải ảnh (tối đa 6 ảnh) thì hệ thống đoán đó là gì, ví dụ "Áo dài lụa đỏ cổ tròn".
   Hệ thống tự điền tên, chọn danh mục, và nhận ra **các màu** có trong ảnh. Ví dụ 4 ảnh áo 4 màu thì ra đủ 4 màu.
2. **Gợi ý giá bán.** Hệ thống đi tìm những sản phẩm giống nhất đang bán trên thị trường và xem họ bán giá bao nhiêu.
   Từ đó gợi ý một mức giá, kèm danh sách sản phẩm tương tự để seller tự kiểm tra.
3. **Cho seller tự chọn mức giá.** Có các mức *Dễ bán*, *Gợi ý*, *Trung bình*, *Cao cấp*, hoặc *Tự nhập*.
   Đặt dưới giá vốn thì hệ thống cảnh báo bán lỗ.
4. **Tính tiền lời** (với hàng in theo yêu cầu, POD): đã trừ giá phôi và phí sàn, seller biết mỗi sản phẩm lời bao nhiêu.
5. **Gợi ý 5 cách đặt tên** và **một đoạn mô tả**, viết dựa trên đúng thông tin seller khai.
6. **Gợi ý thẻ tag ngắn, đúng sản phẩm.** Seller bấm để chọn hoặc bỏ từng thẻ, và tự thêm thẻ của mình.

---

## 4. Seller dùng thế nào (kịch bản demo)

1. Mở form **Thêm sản phẩm**, tải 4 ảnh áo thun (đen, trắng, navy, be).
   Vài giây sau, ô tên tự điền "Áo thun trơn cổ tròn", danh mục tự chọn "Áo thun", 4 màu tự thêm vào.
2. Bấm **Gợi ý**. Cửa sổ "Gợi ý đăng sản phẩm" hiện ra.
3. Chọn 1 trong 5 tên gợi ý.
4. Xem giá gợi ý và chọn mức giá mình muốn.
5. Bấm chọn hoặc bỏ thẻ tag, thêm thẻ riêng nếu muốn.
6. Bấm **Áp dụng tất cả vào form**, kiểm tra lại rồi đăng.

---

## 5. Gợi ý giá hoạt động thế nào (giải thích đơn giản)

Cách làm giống **người đi chợ hỏi giá trước khi bán**:

1. **Làm sạch tên seller gõ.** Bỏ chữ quảng cáo ("giá rẻ", "freeship", emoji). Hiểu cả cách viết tắt ("promax" = "Pro Max").
   Nhận ra combo ("combo 3 cái"), hàng cũ, dung lượng, màu sắc.
2. **Tìm sản phẩm giống nhất.** Hệ thống so tên sản phẩm với khoảng **43.700 sản phẩm** trên Tiki, cộng giá mới cập nhật
   và cả **giá bán thật trên sàn VietCraft** (từ các đơn đã giao thành công).
3. **Ưu tiên đúng mẫu trước.** Gõ "iPhone 17 Pro Max" thì chỉ so với đúng iPhone 17 Pro Max: không lấy iPhone 17 thường,
   cũng không lấy *ốp lưng* iPhone 17. Không đủ thì mới lùi dần: cùng hãng, rồi cùng chất liệu, rồi cùng loại sản phẩm.
4. **Bỏ giá bất thường.** Một vài sản phẩm giá quá cao hoặc quá thấp so với số đông sẽ bị loại.
   Sản phẩm bán được nhiều được tính nặng hơn.
5. **Đưa ra mức giá.** Mức *Dễ bán* rẻ hơn phần lớn thị trường, *Trung bình* nằm giữa, *Cao cấp* đắt hơn phần lớn.
6. **Xem xu hướng tìm kiếm.** Nếu Google cho thấy món này đang được tìm nhiều hơn hẳn tháng trước, giá gợi ý nhích lên
   một chút. Đang ít người tìm thì nhích xuống. Không bao giờ vượt ra ngoài khoảng giá thị trường.
7. **Không cho bán lỗ.** Có giá vốn (ví dụ giá phôi 150.000đ) thì giá gợi ý luôn cao hơn giá vốn ít nhất 30%.

**Dữ liệu giá được cập nhật tự động 2 lần mỗi ngày, lúc 6 giờ sáng và 6 giờ chiều.**
Gặp sản phẩm lạ chưa có dữ liệu, hệ thống tra thêm ngay lúc đó.

---

## 6. Thẻ tag được chọn thế nào

Hệ thống gom thẻ từ nhiều nguồn: các sản phẩm tương tự, thẻ đang dùng trên sàn, Google, và phần viết nội dung.
Sau đó **chỉ giữ thẻ ngắn và đúng sản phẩm**:

- Tối đa 30 ký tự.
- Phải nói đúng loại sản phẩm ("nến thơm…", "ốp lưng…"), hoặc là đặc điểm seller đã ghi (chất liệu, màu, kiểu dáng).
- Bỏ thẻ ghi sai đời máy, bỏ thẻ cắt dở câu, bỏ thẻ của ngành khác.

| Sản phẩm | Trước khi sửa | Bây giờ |
|---|---|---|
| Nến thơm sáp đậu nành | áo thun, set áo váy, chân váy… | nến thơm, sáp đậu nành, nến thơm sáp đậu nành |
| Ốp lưng iPhone 17 Pro Max | "ốp lưng iphone 17 pro max cho iphone 14 pro max" | ốp lưng, ốp lưng iphone 17 pro max |
| Áo thun nam cổ tròn tay ngắn | tròn nam, pt cổ tròn, phá cách… | áo thun nam, áo thun cổ tròn, tay ngắn |

---

## 7. Trung thực là nguyên tắc số một

- **Không bịa giá.** Không tìm được sản phẩm đủ giống thì hệ thống nói thẳng "chưa tìm thấy đủ sản phẩm tương tự",
  không đưa ra một con số cho có.
- **Không bịa thông tin sản phẩm.** Phần viết tên và mô tả chỉ được dùng thông tin seller đã khai. Nếu nó tự thêm
  "chính hãng", "bảo hành", "tốt nhất", hay một chất liệu seller không ghi, hệ thống tự gỡ ra.
- **Seller luôn là người quyết định.** Mọi thứ chỉ là gợi ý. Ô seller đã tự sửa thì hệ thống không ghi đè.
- **Có cảnh báo khi chưa chắc:** giá chênh nhau nhiều, ít sản phẩm để so, hàng cũ, combo.

---

## 8. Kết quả kiểm tra

- **Thử đoán lại giá 1.500 sản phẩm có sẵn:** đoán được khoảng 3/4 số sản phẩm. Với một nửa số đó, giá đoán lệch
  không quá khoảng 22% so với giá thật.
- **Thử 72 sản phẩm thật thuộc 8 ngành**, gồm nhiều cặp cùng loại nhưng khác chất liệu, khác hãng, khác phiên bản
  (ví dụ ví da bò và ví da PU). Có 18/27 cặp xếp đúng thứ tự đắt rẻ, 3 cặp sai, còn lại thiếu dữ liệu.
- **Nhận diện ảnh:** 8/8 ảnh sản phẩm thật nhận đúng loại. Ảnh 4 màu ra đủ 4 màu.
- **Hơn 100 bài kiểm tra tự động** chạy lại mỗi lần sửa code.

---

## 9. Giới hạn hiện tại (nên nói trước khi bị hỏi)

- Dữ liệu giá chủ yếu lấy từ **Tiki**. Một số ngành như đồ thủ công, hàng hiệu, điện thoại đời mới còn ít dữ liệu,
  nên đôi khi hệ thống chỉ báo "chưa đủ dữ liệu".
- Phần viết nội dung và đọc ảnh dùng **dịch vụ Google Gemini bản miễn phí**, có giới hạn số lần dùng mỗi ngày.
  Hết lượt thì tên và mô tả chuyển sang dạng cơ bản, còn gợi ý giá vẫn chạy bình thường.
- Giá combo đang tính bằng giá 1 cái nhân số lượng. Thực tế combo thường rẻ hơn một chút.

---

## 10. Câu hỏi người nghe hay hỏi

**Hỏi: Giá này lấy ở đâu ra, có tin được không?**
Đáp: Lấy từ giá thật của các sản phẩm giống nhất đang bán. Danh sách các sản phẩm đó hiện ngay dưới giá gợi ý,
seller tự xem được. Không đủ căn cứ thì hệ thống báo, không đoán bừa.

**Hỏi: Có lấy dữ liệu Shopee, Lazada không?**
Đáp: Không. Hai sàn đó chặn việc lấy dữ liệu tự động, cố lấy là vi phạm quy định của họ. Hiện dùng Tiki (cho phép
tra cứu công khai), Google, và dữ liệu bán hàng của chính VietCraft.

**Hỏi: Gửi ảnh lên có an toàn không?**
Đáp: Ảnh được thu nhỏ ngay trên máy seller rồi mới gửi đi, chỉ dùng để nhận diện, VietCraft không lưu lại ảnh này. Hệ thống không tự
mở đường link lạ do người dùng gửi.

**Hỏi: Seller không thích gợi ý thì sao?**
Đáp: Bỏ qua, hoặc chọn mức giá khác, tên khác, thẻ khác. Không có gì tự đăng lên khi seller chưa bấm.

**Hỏi: Lỡ gợi ý giá thấp hơn giá vốn thì sao?**
Đáp: Có chặn. Giá gợi ý luôn cao hơn giá vốn ít nhất 30%. Seller tự nhập giá dưới giá vốn thì hiện cảnh báo "bạn sẽ bán lỗ".

---

## 11. Phụ lục: công nghệ (nếu người nghe hỏi sâu)

| Phần | Dùng gì | Vai trò |
|---|---|---|
| Giao diện | React | Form đăng sản phẩm và cửa sổ gợi ý |
| Máy chủ chính | Node.js (Express) | Kiểm tra đăng nhập, giới hạn số lần gọi, chuyển yêu cầu sang dịch vụ AI |
| Dịch vụ AI | Python (FastAPI) | Tìm sản phẩm tương tự, tính giá, lọc thẻ, gọi Gemini |
| So khớp tên sản phẩm | TF-IDF (scikit-learn) | Chấm điểm hai tên sản phẩm giống nhau đến đâu, dựa trên các từ chung, từ hiếm được tính nặng hơn |
| Viết nội dung, đọc ảnh | Google Gemini | Viết tên, mô tả; nhận diện sản phẩm và màu trong ảnh |
| Cơ sở dữ liệu | MongoDB | Sản phẩm, đơn hàng, giá cập nhật, xu hướng tìm kiếm |
| Lịch tự động | APScheduler | Cập nhật giá lúc 6h và 18h mỗi ngày |
