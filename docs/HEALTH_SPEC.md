# Đặc tả điểm sức khoẻ tin đăng (F29, `health-5.0`) và chẩn đoán bán hàng (F28)

Nguồn sự thật là code. Tên hằng số/hàm ghi trong cột "Code" để đối chiếu.

## 1. Năm tiêu chí và trọng số

Trọng số trong `app/core/f29/config/health_weights.json` (tổng 100), đọc qua `constants.load()`.

| Tiêu chí | Trọng số | Cách chấm (điểm con 0–100) | Code |
|---|---|---|---|
| Hình ảnh | 14,5 | Số ảnh đạt chuẩn so với các tin cùng nhóm (xếp hạng phần trăm); bằng hoặc hơn mọi tin = 100. Chưa có ảnh = 0 | `factors.image_row`, `scoring.rank` |
| Mô tả | 23,0 | 50% độ dài (số từ so với tin cùng nhóm) + 50% thông tin (có kích thước, có chất liệu, không chép lại tên: mỗi ý 1/3) | `factors.description_row`, `scoring.rescore`, `DESC_INFO` |
| Từ khoá và tag | 12,3 | 50% có tag + 50% độ phủ các từ khoá cơ hội (đã gắn tag = 1, đã được phủ bằng cách khác = 0,5). Không có tag = 0 | `factors.tags_row` |
| Đánh giá | 26,4 | Bayes: `(tốt + m·p0) / (n + m) × 100`, `m = 5`, `p0 = 0,7922`. Chưa có đánh giá thì dùng p0 | `constants.review_score`, `factors.review_row` |
| Giá bán | 23,8 | 100 nếu giá không đắt hơn 90% hàng tương đồng, hoặc đã có lý do (làm tay, làng nghề). Quá 90%: trừ `50 × độ tin cậy` điểm con (tối đa 50) | `price.HIGH_PCT = 90`, `price.MAX_DROP = 50`, `price.price_sub` |

Nguồn trọng số và tham số (`learned.source` trong cùng file, ngày 21/11/2026):

| Phần | Nguồn |
|---|---|
| Hình ảnh, mô tả, giá | Học từ dữ liệu Tiki |
| Từ khoá và tag, đánh giá | Dữ liệu tổng hợp (`synthetic`), chưa có dữ liệu thật để học |
| Kiểm định | Tương quan trên tập tổng hợp r = 0,649 (`r_test_synthetic`), chưa qua cổng R3 (r ≥ 0,65); AUC trên Tiki 0,576 và chưa hơn bộ trọng số đặt tay (`gates`) |

Vì vậy trọng số là quyết định của nhóm có tham khảo dữ liệu, chưa phải kết quả đã kiểm chứng đầy đủ. Chi tiết: `notes/f29/PROTOCOL.md` mục 8, `notes/f29/register/metrics.json`.

Nhóm so sánh (F29): cùng danh mục nếu có từ 10 tin trở lên, không thì cùng nhóm hàng, không thì toàn sàn (`peers.comparison_set`, `MIN_PEERS = 10`). Mức so sánh được ghi trong `evidence.level`. F28 thêm điều kiện có đơn, xem mục 5.

## 2. Điểm tổng và nhãn

| Mục | Quy tắc | Code |
|---|---|---|
| Điểm tổng | `Σ điểm tiêu chí × 100 / ngân sách`, làm tròn 1 số lẻ | `scoring.score` |
| Ngân sách | Tổng trọng số của tiêu chí có `state` là `scored` hoặc `seller_missing` | `scoring.COUNTED` |
| Bỏ qua tiêu chí thiếu dữ liệu | Tiêu chí `not_applicable` (vd. chưa đủ hàng cùng loại để so giá) hoặc `technical_failure` (ảnh không tải được) không vào ngân sách; trọng số các tiêu chí còn lại tự chia lại. Hiển thị "bỏ qua" | `scoring.COUNTED` |
| Thiếu do người bán | `seller_missing` (chưa có ảnh, mô tả, giá) vẫn tính, được 0 điểm | `factors._row` |
| BR-182 | `>= 80` Tốt · `50–79` Cần cải thiện · `< 50` Kém | `scoring.status_from_score` |
| Độ tin cậy | Thấp/Vừa/Cao theo số tiêu chí tính được và số tin so sánh | `scoring.confidence` |

Cộng tay breakdown ra đúng `score`: `Σ points` các tiêu chí tính được × 100 / ngân sách.

## 3. Khi nào chấm lại (BR-181)

| Cơ chế | Chu kỳ | Code |
|---|---|---|
| Job đêm chấm lại toàn bộ | 00:00 giờ VN mỗi ngày (coi là quá hạn sau 26 giờ) | `scheduler.start_scheduler` (`f29_nightly_rescan`), `nightly.STALE_AFTER` |
| Quét sản phẩm vừa sửa | 5 phút một lần | `scheduler.start_scheduler` (`f29_scan_changed`, `seconds=300`) |

## 4. "+x điểm", việc cần sửa, "Nên sửa trước"

| Mục | Quy tắc | Code |
|---|---|---|
| "+x điểm" hiển thị | `gain_points × 100 / ngân sách`, làm tròn 1 số lẻ. Ngân sách 0 (hiếm): AI/BE giữ `gain_points` thô, còn FE `scoreGain` trả 0 | AI `scoring.shown_points` (dùng ở `diagnosis._gain`, `recommend.mark_primary`), BE `listing-priority.ts priorityOf`; FE `Recommendations.tsx scoreGain` |
| Dùng chung công thức | Thẻ chẩn đoán F28, "thử sửa", "Nên sửa trước" dùng cùng công thức. Chỉ khác ở ca ngân sách 0 (FE trả 0, BE giữ nguyên), không xảy ra khi có ít nhất một tiêu chí tính được | như trên |
| Mức tăng một tiêu chí | `weight × (điểm con mới − cũ) / 100`; mô tả chỉ tính phần độ dài (nửa trọng số) | `scoring.gain`, `scoring.new_sub` |
| Thử sửa | `POST /api/analytics/listings/{id}/health/whatif`. Sao chép `factors`, đổi điểm con tiêu chí bị chạm, chấm lại bằng chính `scoring.score`, trả `score`, `status`, `delta` | `whatif.simulate`, `CHANGE_OF` |
| Đầu vào thử sửa | `images_add` 0–10, `words_add` 0–1000, `tags_fill`, `add_size`, `add_material`, `fix_not_title`. Sai kiểu/âm/quá lớn trả **400** `{"error":"invalid_param"}` theo hợp đồng API của dự án (không phải 422) | `f29_health.WhatIfBody`, `main._tham_so_sai` |
| Định dạng việc cần sửa | `id, kind, title, why, action, field, effort, gain_points, method, evidence, primary, whatif`. `evidence` có `current_value`, `target` (trung vị nhóm), `unit`, `basis_n` (số tin so sánh) | `rec_factors.make`, `recommend.build` |
| Sắp xếp | Chặn trước; sau đó `gain_points / effort` giảm dần, việc kiểm tra thật trước, rồi theo độ tin của phương pháp | `recommend.sort_recs` |
| Việc chính / "Nên làm thêm" | `primary = true` khi `kind == "blocker"`, hoặc `evidence` có `check`, hoặc "+x điểm" hiển thị ≥ 0,5 (`PRIMARY_SHOWN`). Còn lại `primary = false` | `recommend.mark_primary` |
| Việc đầu ở danh sách shop | `top_recommendation` = việc đầu tiên có `primary !== false`; không có thì việc đầu tiên | BE `listing-priority.ts topRecommendation` |
| "Nên sửa trước" (cả shop) | `ưu tiên = tăng × (1 + lượt xem 30 ngày / 30) × (1 + khách_hờ_hững)`, làm tròn 2 số lẻ | BE `listing-priority.ts priorityOf` |
| Tăng | `(max tăng của việc ảnh + tổng tăng việc còn lại) × 100 / ngân sách` (ngân sách 0 → giữ thô), rồi chặn trên ở `100 − điểm` (điểm `null` thì không chặn) | `priorityOf` |
| Khách hờ hững | `base` = tỉ lệ bỏ giỏ của shop `Σ giỏ / Σ lượt xem`. `làm_mượt = (giỏ + 30 × base) / (lượt xem + 30)` (`PRIOR_VIEWS = 30`), `khách_hờ_hững = 1 − làm_mượt / base`, kẹp trong [0, 1]. `base = null` khi shop có dưới 3 sản phẩm có lượt xem (`MIN_VIEWED_PRODUCTS`); `base` null hoặc 0 → khách_hờ_hững = 0 | `cartRate`, `weakInterest` |
| Xếp "Nên sửa trước" (FE) | Có lỗi chặn → Kém → Cần cải thiện → Tốt → chưa chấm; cùng mức thì `priority` giảm dần, rồi điểm tăng dần. Nút "Điểm" xếp lỗi chặn trước rồi điểm tăng dần | FE `healthTiers.ts byPriority`, `byScore` |

Việc có tăng 0 điểm hoặc cảnh báo (bán lỗ, bị từ chối, chưa có ảnh) có `impact = 0` nhưng vẫn là cảnh báo. F29 không đưa tỉ lệ chuyển đổi vào điểm.

## 5. F28: chẩn đoán bán hàng

Cửa sổ 30 ngày (`_live_listing.CUA_SO_PHEU`).

### Nhóm so sánh

| Bước | Quy tắc | Code |
|---|---|---|
| 1 | Cùng danh mục nếu có ≥ 10 sản phẩm khác (`MIN_PEERS`) VÀ tổng đơn 30 ngày của chúng > 0 | `comparison.pick_peers` |
| 2 | Không thì cùng nhóm hàng, cùng điều kiện | `price.product_group` |
| 3 | Không thì toàn sàn | |
| Nhãn | `scope_level` ∈ `category`/`group`/`all`; `scope_label` = "danh mục X" / "nhóm Y" / "toàn sàn" (thiếu danh mục: "nhóm so sánh") | `_live_listing.scope_label` |
| Đường trung vị F27 | `timeseries_live` dùng đúng nhóm này | `_live_listing.comparison` |

### Trạng thái (xét đúng thứ tự)

| Trạng thái | Điều kiện | Code |
|---|---|---|
| `strong` | Nhóm có tỉ lệ mua > 0 VÀ cận dưới Wilson của tỉ lệ mua > tỉ lệ nhóm VÀ lượt xem ≥ ngưỡng. Xét trước `new`. Cờ `opportunity` nếu lượt xem/ngày ≤ phân vị 50 | `market.assess`, `OPPORTUNITY_PCT` |
| `new` | Tuổi tin < 14 ngày | `market.MIN_AGE_DAYS` |
| `no_benchmark` | Nhóm chưa có tỉ lệ mua | `market.assess` |
| `low_exposure` / `low_data` | Lượt xem < ngưỡng; `low_exposure` nếu lượt xem/ngày ≤ phân vị 25 | `market.LOW_EXPOSURE_PCT` |
| `low_conversion` | Cận trên Wilson < tỉ lệ nhóm | `market.assess` |
| `normal` | Còn lại | |

### Kết luận (verdict)

Nhóm thị trường: `strong` → good · `normal` → unclear · `new`, `low_data`, `no_benchmark` → wait · `low_exposure` → unseen · `low_conversion` → bad. Tone: good → good, unclear và wait → neutral, unseen → warn, bad → bad (`verdict.GROUP`, `TONE`).

`listing_ok` = `status == "good"` VÀ không tiêu chí nội dung nào (ảnh, mô tả, tag, giá) được chấm dưới 50 VÀ không có lỗi chặn (`blockers` hoặc việc `kind == "blocker"`). Chưa có kết quả F29 → `null`, khi đó dùng `headline` và `advice` rỗng (`verdict.listing_ok`).

| Nhóm | Tin đăng ổn | Tin đăng còn thiếu |
|---|---|---|
| good | Tin đăng tốt và đang bán ổn | Đang bán ổn dù tin đăng còn thiếu |
| unclear | Tin đăng tốt, bán hàng chưa khác biệt rõ so với hàng cùng loại | Bán hàng chưa khác biệt rõ so với hàng cùng loại |
| wait | Tin đăng đã tốt, đang chờ thêm dữ liệu bán hàng | Chưa đủ dữ liệu bán hàng |
| unseen | Tin đăng tốt nhưng ít người thấy | Ít người thấy và tin đăng còn thiếu |
| bad | Khách xem nhiều nhưng ít mua; tin đăng đã đủ | Khách xem nhiều nhưng ít mua — tin đăng còn thiếu |

Ghi đè: `opportunity` và `listing_ok` khác `false` → tone good, "Khách thấy là mua — tăng lượt xem là việc lợi nhất". Nhóm bad với nguyên nhân `checkout` → lời khuyên "Khách rớt ở bước đặt hàng: xem giá cuối và phí ship" (`verdict.TABLE`, `OPPORTUNITY`, `CHECKOUT`).

### Tham số

| Tham số | Giá trị / công thức | Code |
|---|---|---|
| Ngưỡng lượt xem | `max(30, ceil(3 / tỉ lệ mua của nhóm so sánh))` | `market.min_views`, `MIN_VIEWS_FLOOR`, `MIN_EXPECTED_ORDERS` |
| Khoảng tin cậy | Wilson một phía, z = 1,645 | `market.Z` |
| Dưới ngưỡng | Trả `insufficient_data` kèm hướng dẫn (trừ `strong`) | `market.below_threshold`, `_template.insufficient_with` |
| Bước yếu nhất | Bước (xem → giỏ, giỏ → đơn) có tỉ số thấp nhất so với nhóm so sánh; kèm cờ chắc chắn nếu cận trên Wilson vẫn dưới tỉ lệ của nhóm | `market._weak_step` |
| Phản hồi | Luôn có `mode`, `weakest_step` (khi tính được), `tips` (có con số và `basis`). Tỉ lệ của nhóm bằng 0 hoặc chưa có thì ghi "chưa có dữ liệu" thay vì "0%" | `_live_listing.conversion_live`, `diagnosis.tips`, `diagnosis.cmp_vi` |
| Nguyên nhân | `wait`, `visibility`, `checkout`, `listing`, `not_listing`, `opportunity`, `unknown`; việc đề xuất lấy từ F29 và đã quy đổi "+x điểm" | `diagnosis.diagnose` |

### So với nhóm bán chạy trong nhóm so sánh

| Mục | Quy tắc | Code |
|---|---|---|
| Khi nào chạy | Chỉ khi `state == low_conversion` VÀ nguyên nhân là `listing` hoặc `not_listing` VÀ bước yếu là `view_to_cart` | `_live_listing._peer_diffs`, `diagnosis.diagnose` |
| Nhóm bán chạy | 25% tin có tỉ lệ xem → giỏ cao nhất trong nhóm so sánh, chỉ xét tin có lượt xem ≥ ngưỡng. Câu chữ: "Nhóm bán chạy trong {scope_label} có trung vị …" | `peer_profile.split`, `TOP_SHARE`, `PREFIX` |
| Điều kiện đủ dữ liệu | Nhóm này phải có ≥ 5 tin (`MIN_TOP = 5`), nên danh mục cần ≥ 17 tin đủ lượt xem (`ceil(17 × 0,25) = 5`) | `peer_profile.MIN_TOP` |
| Ảnh, tag | Trung vị nhóm bán tốt hơn trung vị nhóm còn lại ≥ 2 và hơn tin của mình ≥ 2 (không xét tỉ số) | `peer_profile._ahead`, `MIN_GAP` |
| Từ mô tả | Trung vị nhóm bán tốt lớn hơn và ≥ 1,5 × trung vị nhóm còn lại, đồng thời lớn hơn và ≥ 1,5 × tin của mình (không xét chênh tuyệt đối) | `peer_profile._ahead`, `MIN_RATIO` |
| Kích thước | Tỉ lệ ghi kích thước ở nhóm bán tốt hơn nhóm còn lại ≥ 25 điểm phần trăm (`MIN_SIZE_GAP`, dung sai 1e-9) và tin của mình chưa có | `peer_profile.differences` |
