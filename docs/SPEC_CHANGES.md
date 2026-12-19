# Điểm khác với đăng ký (F28, F29)

Mỗi dòng: đăng ký nói gì, đã làm gì, vì sao, bằng chứng.

| # | Đăng ký nói | Đã làm | Vì sao | Bằng chứng |
|---|---|---|---|---|
| 1 | F28.md bước 7: "Chặn sản phẩm quá ít lượt xem. Tỷ lệ mua tính trên 12 lượt xem là con số vô nghĩa" (chỉ nêu việc chặn, không nêu ngưỡng). Con số 30 cố định là hằng `TOI_THIEU_VIEW` của code cũ (`f28_conversion.py`) | Ngưỡng `max(30, ceil(3 / tỉ lệ mua danh mục))` và khoảng Wilson z = 1,645 (`market.min_views`, `market.Z`) | 30 lượt xem với tỉ lệ mua ~2% chỉ kỳ vọng 0,6 đơn, quy tắc cũ gần như đoán mò và báo nhầm "mua kém" | `scripts/f28/simulate.py`: báo nhầm cũ 24,5–57% giảm xuống ≤ 4,5% (bảng 1) |
| 2 | F28.md "Tự quyết": "so tỷ lệ tuyệt đối với trung bình danh mục, hay so mức chênh tương đối? ... Chọn tiêu chí và ghi lý do" | Chọn bước có tỉ số thấp nhất so với danh mục, kèm cờ chắc chắn bằng Wilson (`market._weak_step`) | Đã chọn mức chênh tương đối (tỉ số với danh mục) vì hai bước có tỉ lệ nền rất khác nhau (vd. 7% so với 40%), so tuyệt đối sẽ luôn chọn bước có tỉ lệ thấp. Cờ Wilson để tránh kết luận khi mẫu nhỏ | Test `tests/f29/test_f28_diagnosis.py`; kiểm trên 130 sản phẩm (dữ liệu mô phỏng trên sàn thật): mọi phản hồi có `weakest_step` khi tính được |
| 3 | `mode = "seed_demo"` | `data.mode = "seed_demo"` (`F28_EVENT_MODE`); `meta.source.mode = "live"` | Sự kiện xem/giỏ/đơn do script sinh nên `data.mode` ghi đúng chữ đăng ký bước 6; nhưng đọc từ DB thật của shop thật và `build_meta` cấm `seed_demo` cho shop thật. Có khách thật thì đặt `F28_EVENT_MODE=live` | `_live_listing.CHE_DO_SU_KIEN`, `_live_listing._meta` |
| 4 | Dưới ngưỡng trả `insufficient_data` | Giữ nguyên, nhưng vẫn gửi kèm phần chẩn đoán, `tips` và hướng dẫn (`insufficient_with`) | Chỉ báo "chưa đủ dữ liệu" thì người bán không biết làm gì trong lúc chờ | `_live_listing.conversion_live`; kiểm trên 130 sản phẩm (dữ liệu mô phỏng trên sàn thật): có `tips` có số và `basis` |
| 5 | IMPLEMENT_F26_F41.md (F29) đề xuất 5 trục: Chuyển đổi 0,30; Đánh giá 0,25; Đầy đủ nội dung 0,20; Tồn kho 0,15; Độ mới 0,10 (SRS không liệt kê tiêu chí, nhóm tự định nghĩa) | Dùng 5 tiêu chí khác: hình ảnh, mô tả, từ khoá và tag, đánh giá, giá bán (trọng số mục 1 của `HEALTH_SPEC.md`). Quyết định của nhóm, ghi từng trục bên dưới | Điểm F29 phải đo chất lượng tin đăng mà người bán sửa được | Bảng bên dưới |
| 6 | F28.md "Tự quyết": gợi ý nên suy từ dữ liệu, tìm sản phẩm cùng danh mục tốt hơn rồi xem chúng khác gì; "là chỗ để bạn làm nổi bật" | Có code (`peer_profile.py`). Chạy thử trên dữ liệu hiện tại: không danh mục nào đủ `MIN_TOP` (nhóm bán tốt cần ≥ 5 tin, tức danh mục ≥ 17 tin đủ lượt xem) | Dữ liệu mô phỏng chưa có tín hiệu: chưa danh mục nào có đủ tin có lượt xem tới ngưỡng để tách nhóm 25% | Kết quả Task 8 Step 1 (`scripts/f28/peer_signal.py`). Code giữ nguyên, tự bật khi đủ dữ liệu |
| 7 | F28.md: so với "trung bình danh mục" | Nhóm so sánh lùi dần: danh mục (≥ 10 sản phẩm và có đơn) → nhóm hàng → toàn sàn (`comparison.pick_peers`). Đường trung vị F27 dùng cùng nhóm. Câu chữ ghi rõ nhóm đang so ("trong danh mục X", "nhóm Y", "toàn sàn") | Danh mục ít sản phẩm hoặc chưa có đơn cho tỉ lệ 0%, mọi tin đều bị coi là "chưa có chuẩn" hoặc so với con số vô nghĩa | `tests/f29/test_f28_comparison.py` |
| 8 | (không nêu) | `strong` cần lượt xem ≥ ngưỡng và được xét trước `new`: tin mới mà đã bán rõ tốt vẫn được báo `strong`; dưới ngưỡng thì không | Tránh gọi "bán tốt" khi mới vài lượt xem, nhưng không giấu tín hiệu tốt của tin mới đủ dữ liệu | `test_f28_verdict.py::test_young_strong_*` |
| 9 | (không nêu) | Trạng thái `normal` vào nhóm kết luận `unclear` (tone neutral), không gọi là "bán ổn" | Chênh lệch chưa chắc thì không được nói là tốt | `test_f28_verdict.py::test_every_table_cell_exact` |
| 10 | (không nêu) | Việc chính (`primary`) khi là lỗi chặn, việc kiểm tra, hoặc "+x điểm" hiển thị ≥ 0,5 (trước là điểm thô ≥ 0,1). Danh sách shop lấy việc chính đầu tiên làm `top_recommendation` | Việc chỉ tăng vài phần mười điểm không nên đứng đầu | `test_rec_text.py::test_primary_*`, BE `listing-priority.test.ts` |

## Số phận 5 trục đề xuất (mục 5)

| Trục đề xuất | Kết quả | Lý do |
|---|---|---|
| Chuyển đổi (0,30) | Tách sang F28 | Lẫn "bán ít" với "tin đăng kém": tin tốt chưa có khách vẫn bị trừ điểm, tin xấu có khách vẫn được điểm cao |
| Đánh giá (0,25) | Giữ, trọng số 26,4 | Co ngót Bayes đúng như đề xuất, nhưng `m = 5`, `p0 = 0,7922` thay vì `m ≈ 20` (không dùng sao trung bình, dùng tỉ lệ đánh giá tốt) |
| Đầy đủ nội dung (0,20) | Tách thành 3 tiêu chí: hình ảnh, mô tả, từ khoá và tag | Mỗi phần có cách so riêng với nhóm cùng loại và việc cần sửa riêng |
| Tồn kho (0,15) | Không chấm điểm; hết hàng là lỗi chặn (`variants.stock`) | Quyết định của nhóm: hết hàng là sự cố vận hành chứ không phải chất lượng tin đăng, nên báo thành cảnh báo thay vì trừ điểm |
| Độ mới (0,10) | Không dùng | Quyết định của nhóm: ngày sửa cuối thưởng cho việc sửa chứ không thưởng cho chất lượng, tin tốt không cần sửa lại sẽ bị trừ oan |
| (thêm) Giá bán | Thêm, trọng số 23,8 | So với hàng tương đồng, người bán sửa được và ảnh hưởng tới quyết định mua |

## Bảng 1: mô phỏng ngưỡng (z = 1,645; tỉ lệ mua danh mục 2%)

Giả định (`scripts/f28/simulate.py`): 400 lần chạy mỗi ô, danh mục 20 sản phẩm cùng danh mục có 100–600 lượt xem, tin "kém" có tỉ lệ mua bằng 0,4 lần danh mục, tin bình thường 1,0 lần. Quy tắc "cũ" được cài lại: lượt xem ≥ 30 và tỉ số với danh mục ≤ 0,8. Sai số lấy mẫu khoảng ±1 điểm phần trăm.

Chạy: `PYTHONPATH=. .venv/bin/python -m scripts.f28.simulate` (thuần tính toán, không dùng DB). "Mới" là quy tắc hiện tại, "Cũ" là ngưỡng 30 cố định.

| Lượt xem | Báo nhầm (mới / cũ) | Bắt đúng tin thật sự kém, tỉ số 0,4 (mới / cũ) |
|---|---|---|
| 30 | 0% / 57,0% | 0% / 78,8% |
| 60 | 0% / 40,0% | 0% / 71,5% |
| 150 | 4,0% / 44,2% | 12,5% / 86,0% |
| 300 | 3,0% / 29,8% | 46,5% / 93,5% |
| 600 | 4,5% / 24,5% | 82,0% / 97,8% |

Đánh đổi có chủ đích: ít báo nhầm hơn thì cần nhiều lượt xem hơn mới kết luận "mua kém". Với ít lượt xem, hệ thống nói "chưa đủ dữ liệu" thay vì đoán sai.

## Ghi chú khác

| Mục | Nội dung |
|---|---|
| Hợp đồng lỗi | Đầu vào sai của "thử sửa" trả 400 `invalid_param` theo hợp đồng API của dự án (`main._tham_so_sai`), không phải 422 của FastAPI |
| Quy tắc so nhóm bán tốt | Ảnh/tag hơn ≥ 2 (không xét tỉ số), từ mô tả tỉ số ≥ 1,5 (không xét chênh), kích thước hơn ≥ 25 điểm phần trăm. Chỉ chạy khi `low_conversion`, nguyên nhân `listing`/`not_listing` và bước yếu `view_to_cart` |
