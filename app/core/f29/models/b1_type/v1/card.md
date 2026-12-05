# B1 · Loại hàng từ ảnh và chữ (v1)

- Việc làm: đoán loại hàng (27 loại) từ vector ảnh và chữ SigLIP2 đã đóng băng.
- Dữ liệu: emb_tikifashion.npz 4962 mẫu (bỏ nhãn trung_nien_nu) và emb_amazon_b1.npz 3738 mẫu Amazon Handmade, nhãn theo danh mục người bán (PROTOCOL §13). Có dữ liệu train 21 loại. Còn 6 loại chạy zero-shot.
- Chia: cụm nối khi cos ảnh > 0,95 hoặc cos chữ > 0,999 (5323 cụm). Amazon chia riêng, nối thêm theo shop. group_split 70/15/15, seed 0. Train/val/test: 6081/1313/1306.
- Mẫu test theo loại: ao_khoac_vest 107, ao_so_mi_kieu 49, ao_thun 74, boot 3, dam_vay 84, do_lot_boi 95, do_ngu_do_bo 27, giay_cao_got 48, giay_tay_luoi 41, giay_the_thao 19, ly_tach 83, phu_kien_dien_thoai 67, phu_kien_thoi_trang 15, quan 105, sandal_dep 42, set_do 25, sweater_hoodie 10, trang_suc 90, trang_tri 99, tranh_anh 86, tui 137. Loại dưới 10 mẫu làm macro-F1 nhiễu.
- Mô hình: LogisticRegression ảnh C=10, chữ C=10; gộp log p_ảnh + 1,50·log p_chữ; trộn zero-shot 0,5 (nhiệt độ 100).
- Từ chối: τ = 0,319, chọn trên val để độ đúng phần trả lời ≥ 0,95 (val 0,950). Trên test: từ chối 0,8%, độ đúng phần trả lời 0,941, macro-F1 phần trả lời 0,906.

| Nguồn | Macro-F1 [CI 95%] | Top-1 [CI 95%] | Fused trừ nguồn, top-1 [CI 95%] | McNemar p | Holm p |
|---|---|---|---|---|---|
| img | 0,762 [0,711; 0,799] | 0,821 [0,791; 0,848] | 0,116 [0,093; 0,141] | 7,47e-38 | 2,99e-37 |
| txt | 0,850 [0,817; 0,880] | 0,918 [0,902; 0,934] | 0,019 [0,006; 0,032] | 4,63e-03 | 9,25e-03 |
| probe | 0,903 [0,854; 0,928] | 0,938 [0,923; 0,952] | -0,001 [-0,006; 0,004] | 1,00e+00 | 1,00e+00 |
| fused | 0,899 [0,851; 0,925] | 0,937 [0,921; 0,952] | - | - | - |
| zeroshot_img | 0,570 [0,525; 0,603] | 0,610 [0,568; 0,649] | - | - | - |
| zeroshot_txt | 0,680 [0,632; 0,710] | 0,773 [0,739; 0,806] | - | - | - |
| zeroshot | 0,686 [0,655; 0,718] | 0,796 [0,765; 0,825] | 0,141 [0,114; 0,169] | 2,21e-43 | 1,10e-42 |
| tfidf | 0,832 [0,793; 0,866] | 0,900 [0,879; 0,919] | 0,037 [0,022; 0,054] | 6,40e-07 | 1,92e-06 |

- Trộn zero-shot không khác probe thuần có ý nghĩa thống kê (fused trừ probe, top-1 = -0,001, Holm p = 1,00e+00). Đổi lại, loại chưa có dữ liệu có xác suất.
- Giới hạn: tên Amazon là tiếng Anh, tên VietCraft là tiếng Việt. Kiểm trên VietCraft ở cổng G4 (metrics.json, mục gates).
- Giới hạn: loại mới chỉ được coi là đã học khi qua cổng G3 và G4; loại còn lại vẫn hiện "Chưa áp dụng".
- Giới hạn: loại zero-shot có p tối đa 0,5, nên thường bị từ chối khi τ = 0,32.
- Giới hạn: 6 loại zero-shot không có nhãn test, nên không đo được độ đúng.
