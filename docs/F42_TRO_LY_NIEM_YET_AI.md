# F42 — Trợ lý niêm yết AI (VietCraft AI Studio)

Tài liệu kỹ thuật cho chức năng AI hỗ trợ seller đăng sản phẩm: **nhận diện sản phẩm từ ảnh**, **gợi ý giá bán**,
**gợi ý tiêu đề / mô tả / thẻ tag**. Ghi rõ công nghệ, thuật toán, tham số và vị trí từng file code.

> Cập nhật: 11/2026. Các con số tham số lấy trực tiếp từ code; đổi code thì sửa tài liệu này.

---

## 1. Chức năng làm gì (nhìn từ phía seller)

| Bước | Seller làm | AI làm |
|---|---|---|
| 1 | Tải ảnh sản phẩm (1–6 ảnh, có thể nhiều màu) | Đọc ảnh → **tên sản phẩm**, **danh mục của sàn**, **các màu** (kèm mã màu), chất liệu nhìn thấy; tự điền vào form |
| 2 | Bấm "Gợi ý tên, giá & từ khóa hot" | Lọc tiêu đề seller gõ → tìm sản phẩm tương đồng trên thị trường → **khoảng giá P25–P75 + giá đề xuất** kèm bằng chứng |
| 3 | Chọn mức giá (cạnh tranh / AI đề xuất / trung vị / cao cấp / tự nhập) | Tính **tiền lời** (POD: trừ giá phôi + phí sàn), cảnh báo bán lỗ |
| 4 | Chọn tiêu đề, mô tả, thẻ tag | Gemini viết **5 tiêu đề SEO + mô tả**, chỉ dùng thông tin seller khai; thẻ tag lấy từ dữ liệu thật |

Nền dữ liệu giá được làm mới **2 lần/ngày (6:00 và 18:00)** bằng bộ cào giá Tiki, cộng giá bán thật trên sàn.

---

## 2. Công nghệ sử dụng

| Lớp | Công nghệ | Dùng để |
|---|---|---|
| Dịch vụ AI | **Python 3.12, FastAPI, Pydantic** | API `/api/v1/product/*` |
| Xử lý văn bản / so khớp | **scikit-learn `TfidfVectorizer`**, **SciPy sparse**, **NumPy** | Chỉ mục TF-IDF tiêu đề sản phẩm, tìm sản phẩm tương đồng (cosine) |
| Dữ liệu | **pandas + pyarrow** (đọc parquet), **MongoDB Atlas (pymongo)** | Bộ dữ liệu Tiki ~43.700 tin; giá mới cào; sản phẩm & đơn hàng của sàn; Google Trends |
| Mô hình ngôn ngữ / thị giác | **Google Gemini API (REST)** — `gemini-3.5-flash` → dự phòng `gemini-3-flash-preview`, `gemini-3.1-flash-lite`, `gemini-flash-lite-latest` | Viết tiêu đề/mô tả; **đọc ảnh** nhận diện sản phẩm & màu |
| Xử lý ảnh | **Pillow** | Kiểm tra ảnh thật, thu nhỏ 1024px, chuyển JPEG |
| Cào dữ liệu | **requests** (API tìm kiếm công khai Tiki), **trendspy** (Google Trends) | Giá thị trường, mức quan tâm tìm kiếm |
| Lập lịch | **APScheduler** (`CronTrigger`) + khoá MongoDB | Cào giá 6h/18h, không chạy trùng giữa nhiều tiến trình |
| BE (cổng) | **Node.js + Express + TypeScript** | Xác thực seller, chuyển tiếp sang AI kèm `X-Gateway-Secret`, giới hạn tần suất |
| FE | **React + TypeScript + Vite**, axios, Tailwind, lucide-react, Canvas API | Form đăng sản phẩm, khung AI Studio, thu nhỏ ảnh trước khi gửi |
| Kiểm thử | **pytest**, FastAPI `TestClient` | 126 test tự động + bộ thử 72 sản phẩm thật + backtest |

---

## 3. Kiến trúc & luồng dữ liệu

```
FE (React)                         BE (Express)                          AI-Analysic (FastAPI)
─────────────                      ──────────────                        ─────────────────────
ProductFormModal / Step4 POD
 ├─ ImageRecognitionPanel ──POST /api/seller/analytics/product/recognize-image──► /api/v1/product/recognize-image
 │   (ảnh → base64 1024px)         parseRecognizeImage + rate limit 10/phút        image_recognizer → Gemini (đọc ảnh)
 │
 └─ SmartProductAiModal  ──POST /api/seller/analytics/product/smart-suggestion──► /api/v1/product/smart-suggestion
                                   AiGatewayService (X-Gateway-Secret, X-Shop-Id)   F42Orchestrator.execute()
                                                                                     ├─ input_parser      (lọc tiêu đề)
                                                                                     ├─ comparable_pricing (so giá TF-IDF)
                                                                                     │    ├─ Tiki parquet (cũ)
                                                                                     │    ├─ market_price_listing (cào 6h/18h)
                                                                                     │    └─ sàn: products + đơn đã giao
                                                                                     ├─ market_crawler    (cào ngay nếu thiếu)
                                                                                     ├─ pricing_engine    (giá sàn, cost-plus)
                                                                                     ├─ trend_signal      (Google Trends)
                                                                                     ├─ ai_engine/gemini_client (tiêu đề, mô tả)
                                                                                     ├─ content_validator (chặn khẳng định bịa)
                                                                                     └─ tag_mining / context_resolver
Lịch chạy (trong AI-Analysic): f29_scheduler.market_price_crawl  — 6:00 & 18:00 giờ VN
Lịch chạy (ngoài): collectors/collect_trends.py --daily           — Google Trends hằng ngày
```

---

## 4. Thuật toán chi tiết

### 4.1. Lọc & phân tích tiêu đề seller nhập — `input_parser.py`

Chạy **đầu tiên** cho mọi yêu cầu gợi ý.

1. **Làm sạch**: bỏ emoji; bỏ nhãn quảng cáo trong ngoặc (`[FREESHIP]`, `(VOUCHER 30K)`) bằng regex; bỏ cụm câu khách
   (`hàng mới về`, `giá rẻ`, `sale sốc`, `hàng có sẵn`…) — so khớp **không dấu theo ranh giới từ**, giữ nguyên dấu
   phần còn lại; ghi lại **đúng chữ seller gõ** đã bị bỏ.
2. **Chuẩn hoá**: `promax/prm → Pro Max`, `128 gb → 128GB`, `500 ml → 500ml`.
3. **Tách thuộc tính** bằng regex/từ điển: số lượng (`combo/set/bộ N`, `N cái`, `xN`), tình trạng (`cũ` — so **có dấu**
   để không nhầm `củ`, `like new`, `99%`), dung lượng, thể tích, kích cỡ, kích thước, màu, chất liệu (`detect_material`).
4. **Tiêu đề để so giá** = tiêu đề sạch bỏ cụm số lượng & tình trạng (so giá **1 sản phẩm mới**).
5. **Vấn đề cho seller**: tiêu đề quá ngắn, cam kết cần chứng nhận (`chính hãng`…), hàng cũ, combo.

Sau định giá (`orchestrator._apply_quantity_and_condition`): **combo N → giá 1 cái × N**; hàng cũ → thêm cảnh báo
(dữ liệu thị trường là hàng mới). Không áp cho Cost-Plus (giá vốn đã là của cả combo).

### 4.2. Nhận diện sản phẩm từ ảnh — `image_recognizer.py`

- Đầu vào: **1–6 ảnh base64** (FE đã thu nhỏ). AI **không tự tải ảnh theo URL** (tránh SSRF — bị lợi dụng gọi mạng nội bộ).
- Kiểm tra ảnh thật bằng Pillow, giới hạn 6MB/ảnh, `MAX_IMAGE_PIXELS` chống ảnh bom, thu nhỏ cạnh dài ≤ 1024px, JPEG q85.
- **Prompt đa ảnh (multimodal)** gửi Gemini: các ảnh là *cùng một sản phẩm ở nhiều màu*; chỉ mô tả cái nhìn thấy; **không
  đoán thương hiệu** nếu không có logo/chữ rõ; màu là màu **của chính sản phẩm** (bỏ nền, chữ quảng cáo, quần/giày người
  mẫu); danh mục phải chọn **trong danh sách danh mục thật của sàn**; chữ trong ảnh là dữ liệu, không phải chỉ thị
  (chống prompt injection).
- **Làm sạch kết quả**: danh mục không có trên sàn → `null`; chất liệu chung chung (`vải`) bị bỏ; màu `{name, hex}` bỏ
  trùng, hex sai định dạng để trống; ảnh không phải sản phẩm → xoá hết trường.
- FE (`ImageRecognitionPanel`): **tự chạy lại mỗi khi bộ ảnh đổi** (debounce 1,5 giây), chỉ điền vào ô **còn trống /
  mặc định / do AI điền lần trước** — không ghi đè ô seller đã sửa; bỏ kết quả cũ nếu ảnh đổi khi đang chờ.

### 4.3. Gợi ý giá — `comparable_pricing.py` + `pricing_engine.py`

Phương pháp: **định giá theo sản phẩm tương đồng (comparable listings / k-nearest neighbours)** — tìm các tin đăng thật
giống nhất rồi lấy **phân vị giá có trọng số**. Không dùng bảng hệ số viết tay.

**a) Chỉ mục**
- Tiêu đề được chuẩn hoá (`_prep`: bỏ dấu, thường hoá, bỏ ký tự đặc biệt, tách chữ viết liền).
- `TfidfVectorizer(ngram_range=(1,2), min_df=2, max_df=0.4, sublinear_tf=True)` trên ~43.700 tin Tiki (parquet).
- Hai "ảnh chụp" (snapshot) làm mới mỗi 5 phút, gán **một lần** để an toàn đa luồng:
  - **Giá mới cào** (`market_price_listing` 14 ngày gần nhất + `external_market_products`), chỉ tin **hợp lệ**.
  - **Sàn VietCraft**: sản phẩm đang bán (giá biến thể rẻ nhất) + **giá bán thật trong đơn đã giao** 180 ngày
    (bỏ đơn giả lập `is_simulated`, đơn huỷ, đơn hoàn tiền; giá trung vị mỗi sản phẩm; số đã bán làm trọng số).

**b) Tìm ứng viên**: độ tương đồng **cosine** (tích ma trận TF-IDF đã chuẩn hoá L2), lấy top 120 → lọc → tối đa 40.
Mỗi nguồn có **bộ đếm riêng** (Tiki cũ / giá mới / sàn). Cùng sản phẩm có trong Tiki cũ và bản mới cào → giữ giá mới.

**c) Lọc theo bậc (`search_detail`)** — bậc trên đủ dữ liệu thì dùng, không thì lùi và **ghi rõ thiếu gì**:
1. **Đúng mẫu** khi tiêu đề nêu hãng/dòng + số đời (`model_signature`, vd `iphone 18 pro max`, `galaxy a17`): tin phải
   chứa đủ các từ của mẫu **và cùng hậu tố phiên bản** (`iPhone 17` ≠ `17 Pro`). Từ hãng phải là chữ Latin **hiếm**
   (< 0,5% số tin) để không nhầm từ thường gõ không dấu.
2. **Đúng hãng + đúng chất liệu** → **đúng hãng** → **đúng chất liệu** (`query_brand`, `detect_material`).
3. **Cùng loại**: 2 chữ đầu tiêu đề (danh từ chính tiếng Việt) trùng nhau, rồi mới tới 1 chữ đầu.
- Luôn tách **phụ kiện ↔ hàng chính** (`_is_accessory`: danh sách dấu hiệu + tiêu đề mở đầu bằng "Ốp").
- **Đa dạng hoá** (`_diversify`): mỗi dòng sản phẩm (7 chữ đầu, giá lệch < 10%) tối đa 2 tin — 4 biến thể cùng giá
  không được chiếm hết kết quả.

**d) Ước lượng (`estimate`)**
- Ngưỡng tương đồng: `max(0,18; 0,55 × tin giống nhất)` (bỏ ngưỡng tương đối khi đã phải lùi bậc).
- Cần ≥ 3 tin, **hoặc** 1–2 tin **đúng mẫu** đã bán ≥ 20 (Tiki gộp mọi người bán vào một tin).
- Trọng số: `w = similarity² × (1 + 0,15·ln(1 + số đã bán))`.
- Loại ngoại lai bằng **MAD trên log-giá**: giữ `|ln p − median| ≤ 3 × 1,4826 × MAD`.
- **Phân vị có trọng số** trên log-giá → P25, P50, P75, P90 (nội suy theo trọng số tích luỹ).
- Độ tin cậy: `n_eff = (Σw)² / Σw²`;
  **cao** nếu n_eff ≥ 6, tương đồng TB ≥ 0,40, P75/P25 ≤ 2,2; **trung bình** nếu n_eff ≥ 3,5, ≥ 0,28, ≤ 3,5;
  còn lại **thấp**. Đúng mẫu + bán nhiều → tối thiểu trung bình. Phải lùi bậc → **thấp** kèm ghi chú.
- Làm tròn kiểu niêm yết, nửa lên: < 100k → 1.000đ; < 1 triệu → 5.000đ; còn lại → 10.000đ.

**e) Chuỗi dự phòng** (`orchestrator._resolve_pricing`): tương đồng → tên tương tự trên sàn → cả danh mục trên sàn
(IQR) → **Cost-Plus** (giá vốn × (1 + biên mặc định 30%)) → "chưa đủ dữ liệu" (không bịa giá).

**f) Giá sàn theo giá vốn** (`_apply_cost_floor`): có giá vốn (POD: `base_cost` phôi) thì giá đề xuất ≥ **giá vốn × 1,3**;
cảnh báo khi thị trường sát/dưới giá vốn. FE tính **tiền lời = giá niêm yết ÷ (1 + % phí sàn) − giá phôi**.

**g) Cào thêm theo yêu cầu**: chưa có dữ liệu **hoặc** độ tin cậy thấp → gọi Tiki ngay 1 request (timeout 6s) theo
**tên mẫu** nếu có, mỗi từ khoá tối đa 1 lần/12 giờ, rồi tính lại.

### 4.4. Tín hiệu nhu cầu Google Trends — `trend_signal.py`

Google Trends **không có giá**, chỉ dùng để **dịch giá đề xuất bên trong P25–P75**:
- Khớp từ khoá Trends **nguyên cụm liền nhau** trong tiêu đề (dài nhất).
- Động lượng = trung bình 28 ngày gần nhất / trung bình 56 ngày trước đó (dữ liệu `daily`, cần ≥ 60 điểm, trung bình
  trước ≥ 5 trên thang 0–100 để tránh nhiễu).
- ≥ +20% → giá đề xuất = (P50+P75)/2; ≤ −20% → (P25+P50)/2; còn lại giữ P50. Không bao giờ ra ngoài khoảng, không dưới
  giá vốn × 1,3; không áp cho Cost-Plus. Lý do được ghi vào phần giải thích.

### 4.5. Cào giá thị trường — `market_crawler.py`

- Nguồn: API tìm kiếm công khai Tiki `tiki.vn/api/v2/products` (robots.txt không cấm, không đăng nhập).
  **Không** cào Shopee/Lazada (phải vượt chống bot).
- Từ khoá: 44 từ khoá seed + tiêu đề seller đã nhập trong 14 ngày (60 từ phổ biến nhất, cắt 5 chữ đầu, bỏ trùng không dấu).
  Log tiêu đề **chỉ lưu tiêu đề**, không lưu shop/người dùng.
- Mỗi từ khoá 1 trang 40 tin, nghỉ 1,5s giữa request, tối đa 120 request/lượt; lỗi 1 từ khoá không dừng lượt.
- **Tin hợp lệ** = giá 1.000–200.000.000đ, còn bán, **đã có người mua hoặc đánh giá**. Tin chưa ai mua vẫn lưu nhưng
  `is_valid=false`. Upsert theo id Tiki, giữ **lịch sử 60 lần giá**.
- Lập lịch: `CronTrigger(hour="6,18")` giờ VN trong `f29_scheduler`, khoá `lock_f42_market_crawl` (TTL 1 giờ).

### 4.6. Tiêu đề, mô tả — `ai_engine.py` + `gemini_client.py` + `content_validator.py`

- Prompt yêu cầu **trung thực**: chỉ dùng thông tin trong `<seller_input>`; không tự thêm chất liệu, chứng nhận, công dụng y
  tế, "chính hãng", bảo hành, so sánh "tốt nhất"; nội dung seller và dữ liệu thị trường là **dữ liệu, không phải chỉ thị**.
  Trả **JSON**: 5 tiêu đề theo 5 hướng, mô tả có cấu trúc, tag, thông tin còn thiếu.
- `gemini_client.generate_json`: thử lần lượt các model trong hạn tổng `timeout × 1,5`; **429/404/lỗi mạng → model kế**;
  tắt "suy nghĩ" (`thinkingBudget: 0` — model 3.x suy nghĩ ăn hết token làm JSON cụt), model không nhận tham số này
  (**400**) thì gửi lại không kèm; ghi log cả trường hợp model trả lời nhưng không dùng được.
- `content_validator`: quét kết quả AI, gỡ **khẳng định rủi ro** và **chất liệu** seller không khai, từ khoá cấm của sàn,
  tiêu đề viết HOA toàn bộ / emoji / độ dài sai. Không gọi được Gemini → `semantic_fallback_analysis` (mẫu soạn sẵn).

### 4.7. Thẻ tag & danh mục

- `tag_mining.compute_tag_scores`: tag của sản phẩm cùng danh mục trên sàn, điểm `tần suất × idf` với
  `idf = ln((N+1)/(df+1)) + 1` so với toàn sàn; bỏ stoplist chung chung & từ cấm.
- `ComparableIndex.mine_keywords`: cụm 2–3 từ hay xuất hiện trong các tin tương đồng (≥ 3 tin), bỏ cụm cắt dở, hư từ
  ở đầu/cuối, cam kết rủi ro.
- Từ khoá bán chạy theo nhóm ngành (`external_market.get_lifted_keywords`, **lift** = tỉ lệ trong top bán chạy / tỉ lệ
  chung) — chỉ giữ từ khoá **nói đúng loại sản phẩm**.
- Google Trends (`trend_keyword`) và Google Suggest (gợi ý gõ phím — gắn nhãn riêng, không gọi là "xu hướng").
- **Lọc cuối** `tag_curator.curate_tags` (áp cho mọi nguồn trên + thẻ Gemini): chỉ giữ thẻ **≤ 30 ký tự, ≤ 6 từ**;
  bỏ thẻ chứa số/đời máy seller không ghi ("iphone 14" khi đăng iPhone 17), cam kết rủi ro, từ cấm, hư từ ở đầu/cuối;
  thẻ phải **chứa tên loại sản phẩm**, hoặc là **thuộc tính seller tự ghi** (chất liệu, màu, kiểu dáng: "cổ tròn",
  "men rạn"), hoặc là thương hiệu. Bổ sung thẻ ghép từ chính tên seller ("áo thun cổ tròn"); trùng thì giữ bản có dấu;
  tối đa 10 thẻ. FE: seller **bấm để chọn/bỏ** từng thẻ (chọn sẵn 5 thẻ đầu), **tự thêm thẻ**, chỉ thẻ đã chọn được áp dụng.
- Danh mục: `ContextResolver` (TF-IDF + cosine trên tên danh mục) và **bỏ phiếu theo danh mục của các tin tương đồng**
  (`_vote_category_from_comparables`); độ chắc < 75% → yêu cầu seller xác nhận.

---

## 5. Vị trí và chức năng từng file

### 5.1. AI-Analysic (Python) — `AI-Analysic/app/services/f42/`

| File | Chức năng |
|---|---|
| `orchestrator.py` | **Điều phối**: nhận yêu cầu → lọc tiêu đề → lấy dữ liệu → so giá (+cào theo yêu cầu) → giá → Trends → combo/hàng cũ → tag → Gemini → kiểm duyệt → ghép phản hồi (kể cả trường tương thích FE `pricing_insight`) |
| `input_parser.py` | Lọc & phân tích tiêu đề seller (mục 4.1) |
| `image_recognizer.py` | Nhận diện sản phẩm/màu từ 1–6 ảnh (mục 4.2) |
| `comparable_pricing.py` | Chỉ mục TF-IDF, tìm tin tương đồng theo bậc, đa dạng hoá, ước lượng phân vị, nhận diện mẫu/hãng/phụ kiện, nạp dữ liệu sàn & giá mới cào (mục 4.3) |
| `pricing_engine.py` | Chuyển ước lượng thành `PricingResult` có giải thích; giá sàn theo giá vốn; Cost-Plus; giá theo danh mục (IQR); đọc giá sàn (`fetch_live_listings`) & giá đã bán (`fetch_sold_items`); nhận diện chất liệu |
| `market_crawler.py` | Cào giá Tiki 2 lần/ngày + cào theo yêu cầu; log tiêu đề seller (mục 4.5). Chạy tay: `python -m app.services.f42.market_crawler` |
| `trend_signal.py` | Tín hiệu nhu cầu Google Trends, dịch giá trong khoảng (mục 4.4) |
| `gemini_client.py` | Gọi Gemini trả JSON, chuỗi model dự phòng, ảnh inline (mục 4.6) |
| `ai_engine.py` | Prompt viết tiêu đề/mô tả; dựng `ContentResult`; phân tích dự phòng khi không có Gemini |
| `content_validator.py` | Kiểm duyệt nội dung AI: khẳng định bịa, chất liệu không khai, từ cấm, định dạng tiêu đề |
| `market_aggregator.py` | Dữ liệu sàn theo tên tương tự; từ khoá Google Trends (Mongo) + Google Suggest |
| `tag_mining.py` | Chấm điểm thẻ tag theo danh mục (tần suất × idf) |
| `tag_curator.py` | Lọc thẻ cuối cùng: ngắn, đúng loại sản phẩm, đúng đời máy, không trùng |
| `context_resolver.py` | Đoán danh mục bằng TF-IDF + cosine |
| `external_market.py` | Nạp bộ dữ liệu Tiki parquet; phân nhóm ngành (mô hình `category_classifier.joblib`); từ khoá lift. *`predict_price_band_ml` / `get_market_prices` hiện **không được luồng giá dùng*** |
| `schemas.py` | Mô hình dữ liệu Pydantic: `SuggestionRequest` (targetMargin 0–3), `PricingResult` (`demand_signal`), `UnifiedSuggestionResponse` (`input_analysis`)… |
| `config.py` | Tham số qua biến môi trường: model Gemini, timeout, ngưỡng mẫu, giá sàn ×1,3, biên mặc định 30%… |
| `vi_text.py` | Xử lý tiếng Việt: chuẩn NFC, bỏ dấu, tách từ, so cụm theo ranh giới từ |
| `__init__.py` | Xuất `F42Orchestrator` |

Các file khác của AI-Analysic:

| File | Chức năng |
|---|---|
| `app/api/v1/f42_smart_suggestion.py` | Endpoint `GET/POST /api/v1/product/smart-suggestion`, `POST /api/v1/product/recognize-image` (400 ảnh sai, 503 AI không trả lời) |
| `app/core/f29_scheduler.py` | `market_price_crawl` + đăng ký lịch 6h/18h (cùng bộ lập lịch F29) |
| `app/collectors/collect_trends.py`, `store_mongo.py` | Thu thập Google Trends (trendspy) vào `trend_keyword`, `trend_interest`, `trend_related` |
| `scripts/train_f42_models.py` | Huấn luyện mô hình phân nhóm ngành (TF-IDF + `SGDClassifier`), mô hình phân vị giá (`HistGradientBoostingRegressor` loss quantile), bảng lift |
| `scripts/f42_bigtest.py` | Bộ thử diện rộng 72 sản phẩm thật, 27 cặp so sánh (kết quả: `scripts/f42_bigtest_report.md`) |
| `app/data/seed_keywords.do-not-remove.json` | 44 từ khoá seed (Trends + cào giá) |
| `../data-li/data-li/clean/tiki23.parquet`, `tiki26.parquet` | Bộ dữ liệu Tiki nền |

Test (`AI-Analysic/tests/`):

| File | Kiểm tra |
|---|---|
| `test_f42_input_parser.py` | Lọc tiêu đề, combo, hàng cũ, cam kết rủi ro, `input_analysis` |
| `test_f42_market_crawl.py` | Cào & kiểm tra hợp lệ, cào theo yêu cầu, Trends, lịch 6h/18h, đúng mẫu/hãng/chất liệu, phụ kiện, đa dạng hoá |
| `test_f42_platform_sold.py` | Giá bán thật từ đơn đã giao |
| `test_f42_image_recognition.py` | Đọc ảnh, nhiều ảnh, làm sạch màu/danh mục, chuỗi model Gemini |
| `test_f42_price_review_fixes.py`, `test_f42_pricing_fixes.py`, `test_f42_edge_cases.py` | Lọc cùng loại, Cost-Plus, giá sàn, làm tròn, kiểm duyệt nội dung… |

### 5.2. BE (Express + TypeScript)

| File | Chức năng |
|---|---|
| `BE/src/modules/analytics/presentation/seller-analytics.router.ts` | Bảng route chuyển tiếp: `/product/smart-suggestion`, `/product/recognize-image` (`parseRecognizeImage`: ≤ 6 ảnh, ≤ ~12MB; giới hạn 10 lần/phút) |
| `BE/src/modules/analytics/application/ai-gateway.service.ts` | Gọi AI-Analysic kèm `X-Gateway-Secret`, `X-Shop-Id`, timeout ≥ 20s |
| `BE/src/app/middleware/rate-limit.middleware.ts` | `userRateLimit` |
| `BE/src/modules/product/application/blank-client.service.ts` | Lấy phôi từ xưởng in (giá vốn `variations[].base_cost`) |

### 5.3. FE (React + TypeScript)

| File | Chức năng |
|---|---|
| `FE/src/modules/seller/components/SmartProductAiModal.tsx` | Khung **VietCraft AI Studio**: tiêu đề, mô tả, tag, định giá, **chọn mức giá** (cạnh tranh / AI / trung vị / cao cấp / tự nhập + cảnh báo), tiền lời POD sau phí sàn, phần "AI hiểu sản phẩm của bạn là" |
| `FE/src/modules/product/components/ImageRecognitionPanel.tsx` | Nhận diện từ ảnh: thu nhỏ ảnh (Canvas), gửi tối đa 6 ảnh, tự điền tên/danh mục/màu, nút áp dụng |
| `FE/src/modules/product/components/ProductFormModal.tsx` | Form "Thêm sản phẩm": gắn khung AI & khối nhận diện; gộp chất liệu AI (`mergeMaterials`) |
| `FE/src/modules/product/components/ProductFormBasicFields.tsx` | Nút "Gợi ý tên, giá & từ khóa hot", ô chất liệu (một ô duy nhất) |
| `FE/src/modules/seller/components/create-product/Step4ProductDetails.tsx` | Bước 4 tạo sản phẩm POD: giá phôi = `base_cost` cao nhất của biến thể đã chọn, truyền % phí sàn cho AI |
| `FE/src/modules/analytics/services/analyticsApi.ts` | `getSmartProductSuggestion`, `recognizeProductImage` + kiểu dữ liệu |

---

## 6. Dữ liệu MongoDB

| Database / collection | Nội dung | Ghi bởi |
|---|---|---|
| `data-collection.market_price_listing` | Giá Tiki mới cào: giá, giá gốc, đã bán, đánh giá, `is_valid`, lịch sử giá | `market_crawler` |
| `data-collection.f42_query_log` | Tiêu đề seller đã nhập (cắt 5 chữ), số lần, lần cào theo yêu cầu gần nhất | `market_crawler` |
| `data-collection.external_market_products` | Bộ tin Tiki nạp sẵn (đọc thêm các tin hợp lệ) | nạp thủ công |
| `data-collection.trend_keyword`, `trend_interest`, `trend_related` | Google Trends | `collect_trends.py` |
| `data-collection.collector_run` | Nhật ký các lượt cào | `market_crawler`, collectors |
| `vietcraft.products`, `product_variants`, `orders`, `categories` | Sản phẩm, giá biến thể, đơn đã giao, danh mục của sàn | BE (đọc) |
| `vietcraft.scheduler_locks` | Khoá chống chạy trùng lịch | `f29_scheduler` |

---

## 7. Cấu hình (biến môi trường AI-Analysic)

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `GEMINI_API_KEY` | — | Key Gemini (bắt buộc cho tiêu đề/mô tả/nhận diện ảnh) |
| `F42_LLM_MODEL` | `gemini-3.5-flash` | Model chính |
| `F42_LLM_FALLBACK_MODELS` | `gemini-3-flash-preview,gemini-3.1-flash-lite,gemini-flash-lite-latest` | Model dự phòng |
| `F42_LLM_TIMEOUT_S` | `12` | Timeout mỗi lần gọi (tổng ≤ 1,5×) |
| `F42_COST_MIN_SUGGEST_RATIO` | `1.30` | Giá đề xuất tối thiểu = giá vốn × hệ số |
| `F42_DEFAULT_TARGET_MARGIN` | `0.30` | Biên Cost-Plus mặc định |
| `F42_LIVE_FILTER_STRICT` | `true` | Chỉ lấy sản phẩm công khai (PUBLISHED/ACTIVE/APPROVED) |
| `F42_GOOGLE_SUGGEST_ENABLED` | `true` | Bật gợi ý Google Suggest |
| `ENABLE_INPROCESS_SCHEDULER` | `true` | Bật lịch (cào 6h/18h) trong tiến trình web |
| `MONGODB_URI` / `MONGO_DB_DATA` / `MONGO_DB_LIVE` | — / `data-collection` / `vietcraft` | Kết nối dữ liệu |

---

## 8. Kiểm chứng & số liệu

- **126 test tự động** (pytest) — chạy:
  `cd AI-Analysic && .venv/Scripts/python.exe -m pytest tests/test_f42_*.py tests/test_cccd_ocr_parsing.py -q`
- **Backtest** 1.500 tin Tiki (bỏ chính tin đó ra rồi đoán): độ phủ ~72–73%, sai số trung vị ~22–23%, nhóm tin cậy cao ~9–10%.
- **Bộ thử 72 sản phẩm thật** (8 ngành, 27 cặp cùng loại khác chất liệu/hãng/phiên bản): 57/69 có giá, 18/27 cặp đúng
  thứ tự, 3 sai, 6 thiếu dữ liệu — `scripts/f42_bigtest.py`.
- **Nhận diện ảnh**: 8/8 ảnh sản phẩm thật trên sàn nhận đúng loại; ảnh 4 màu ra đúng 4 màu (bỏ nền & logo).

## 9. Giới hạn đã biết

- Dữ liệu giá chủ yếu từ **Tiki** (một số ngành thủ công, hàng hiệu như Nike, điện tử đời mới còn thiếu) — khi thiếu, hệ
  thống báo "chưa đủ dữ liệu" hoặc ghi rõ đang tham khảo cùng loại/khác hãng, **không bịa giá**.
- Từ điển lọc tiêu đề (câu quảng cáo, màu, từ chỉ hàng cũ) là danh sách cố định — cần bổ sung khi seller dùng cách nói mới.
- Gemini bản miễn phí hay **hết hạn mức (429)**; khi mọi model đều hết, tiêu đề/mô tả dùng mẫu soạn sẵn và nhận diện ảnh báo lỗi.
- Giá combo = giá lẻ × số lượng (thực tế combo thường rẻ hơn một chút — đã ghi trong giải thích).
- Lịch cào 6h/18h chỉ chạy khi dịch vụ AI-Analysic đang bật; Google Trends chạy bằng lịch ngoài (`collect_trends.py --daily`).
