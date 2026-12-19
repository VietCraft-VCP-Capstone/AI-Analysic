"""
Kiểm thử diện rộng gợi ý giá F42 trên dữ liệu thật: nhiều ngành, cùng sản phẩm khác chất liệu/thương hiệu/phiên bản.
Chạy giống luồng thật (lọc tiêu đề → so giá → cào Tiki theo yêu cầu khi thiếu/yếu) nhưng KHÔNG gọi Gemini
và KHÔNG ghi log tiêu đề seller (record_seller_query) để khỏi lẫn dữ liệu thử vào dữ liệu seller.
Chạy:  cd AI-Analysic && .venv/Scripts/python.exe -X utf8 scripts/f42_bigtest.py [--no-crawl]
(kết quả chi tiết ghi ra scripts/f42_bigtest_result.json)
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, ".")
from app.services.f42.comparable_pricing import ComparableIndex  # noqa: E402
from app.services.f42.input_parser import parse_seller_input  # noqa: E402
from app.services.f42.market_crawler import fetch_on_demand  # noqa: E402
from app.services.f42.orchestrator import _get_data_db, _get_live_db  # noqa: E402
from app.services.f42.pricing_engine import pricing_from_comparables  # noqa: E402

OUT = Path(__file__).with_name("f42_bigtest_result.json")
CRAWL = "--no-crawl" not in sys.argv

# (mã, tiêu đề seller gõ, chất liệu seller chọn)
PRODUCTS = [
    # --- Túi / ví / giày: chất liệu & thương hiệu
    ("tui_dabo", "Túi xách nữ da bò thật", ""), ("tui_pu", "Túi xách nữ da PU", ""),
    ("vi_dabo", "Ví nam da bò thật", ""), ("vi_pu", "Ví nam da PU", ""),
    ("giay_nike", "Giày Nike Air Force 1 trắng", ""), ("giay_noname", "Giày sneaker trắng nam", ""),
    ("giay_adidas", "Giày Adidas Ultraboost", ""), ("dep_da", "Dép da bò nam", ""), ("dep_nhua", "Dép nhựa đi trong nhà", ""),
    ("balo_laptop", "Balo laptop nam chống nước", ""),
    # --- Quần áo: chất liệu
    ("ao_cotton", "Áo thun nam cotton 100%", ""), ("ao_poly", "Áo thun nam polyester", ""),
    ("somi_lua", "Áo sơ mi nữ lụa tơ tằm", ""), ("somi_voan", "Áo sơ mi nữ voan", ""),
    ("khan_lua", "Khăn lụa tơ tằm", ""), ("khan_len", "Khăn len quàng cổ", ""),
    ("ao_dai", "Áo dài lụa truyền thống", ""), ("non_la", "Nón lá Huế", ""),
    # --- Trang sức
    ("nhan_bac", "Nhẫn bạc 925 nữ", ""), ("nhan_hopkim", "Nhẫn hợp kim nữ", ""),
    ("daychuyen_vang", "Dây chuyền vàng 18k nữ", ""), ("daychuyen_bac", "Dây chuyền bạc 925 nữ", ""),
    ("vong_tramhuong", "Vòng tay trầm hương", ""),
    # --- Gia dụng: thương hiệu & chất liệu
    ("binh_elmich", "Bình giữ nhiệt Elmich 500ml", ""), ("binh_inox", "Bình giữ nhiệt inox 500ml", ""),
    ("noi_sharp", "Nồi cơm điện Sharp 1.8L", ""), ("noi_sunhouse", "Nồi cơm điện Sunhouse 1.8L", ""),
    ("chao_tefal", "Chảo chống dính Tefal 24cm", ""), ("chao_noname", "Chảo chống dính 24cm", ""),
    ("coc_su", "Cốc sứ Bát Tràng vẽ tay", ""), ("coc_thuytinh", "Cốc thủy tinh uống nước", ""),
    ("bat_gom", "Bát gốm Bát Tràng", ""), ("bat_melamine", "Bát nhựa melamine", ""),
    ("thot_nghien", "Thớt gỗ nghiến", ""), ("thot_nhua", "Thớt nhựa", ""),
    ("ban_occho", "Bàn gỗ óc chó", ""), ("ban_thong", "Bàn gỗ thông", ""),
    ("ghe_may", "Ghế mây đan", ""), ("ghe_nhua", "Ghế nhựa", ""),
    # --- Thủ công mỹ nghệ (ngành chính của sàn)
    ("nen_daunanh", "Nến thơm sáp đậu nành", ""), ("nen_parafin", "Nến thơm sáp parafin", ""),
    ("tranh_theu", "Tranh thêu tay hoa sen", ""), ("tranh_canvas", "Tranh canvas treo tường", ""),
    ("gio_coi", "Giỏ cói đan tay", ""), ("gio_nhua", "Giỏ nhựa đựng đồ", ""),
    ("den_long", "Đèn lồng Hội An", ""), ("tuong_go", "Tượng gỗ phong thủy", ""), ("tui_coi", "Túi cói đi biển", ""),
    # --- Điện tử: đời máy / thương hiệu
    ("ip17pm", "iPhone 17 Pro Max", ""), ("ip17p", "iPhone 17 Pro", ""), ("ip17", "iPhone 17", ""),
    ("ss_s25u", "Samsung Galaxy S25 Ultra", ""), ("ss_a17", "Samsung Galaxy A17", ""),
    ("airpods", "Tai nghe AirPods Pro 2", ""), ("tainghe_bt", "Tai nghe bluetooth không dây", ""),
    ("anker", "Sạc dự phòng Anker 10000mAh", ""), ("sac_noname", "Sạc dự phòng 10000mAh", ""),
    ("chuot_logi", "Chuột Logitech G102", ""), ("chuot_noname", "Chuột không dây", ""),
    ("op_ip17", "Ốp lưng iPhone 17 Pro Max", ""),
    # --- Mỹ phẩm / thực phẩm
    ("kcn_anessa", "Kem chống nắng Anessa", ""), ("kcn_noname", "Kem chống nắng", ""),
    ("srm_laroche", "Sữa rửa mặt La Roche-Posay", ""), ("son_mac", "Son MAC", ""),
    ("caphe_tn", "Cà phê Trung Nguyên", ""), ("matong", "Mật ong rừng", ""),
    # --- Tiêu đề "bẩn" như seller hay gõ
    ("ban_combo", "🔥 Combo 2 cốc sứ Bát Tràng vẽ tay FREESHIP giá rẻ", ""),
    ("ban_cu", "iPhone 17 Pro Max 256GB cũ 99%", ""),
    ("vague", "đồ đẹp", ""),
]

# Cặp phải có giá A > B (cùng loại, khác chất liệu / thương hiệu / phiên bản) — lẽ thường thị trường
PAIRS = [
    ("tui_dabo", "tui_pu", "da bò > da PU"), ("vi_dabo", "vi_pu", "da bò > da PU"),
    ("giay_nike", "giay_noname", "Nike > không thương hiệu"), ("dep_da", "dep_nhua", "da > nhựa"),
    ("somi_lua", "somi_voan", "lụa tơ tằm > voan"), ("khan_lua", "khan_len", "lụa tơ tằm > len"),
    ("nhan_bac", "nhan_hopkim", "bạc 925 > hợp kim"), ("daychuyen_vang", "daychuyen_bac", "vàng 18k > bạc"),
    ("binh_elmich", "binh_inox", "Elmich > không thương hiệu"), ("noi_sharp", "noi_sunhouse", "Sharp ≥ Sunhouse"),
    ("chao_tefal", "chao_noname", "Tefal > không thương hiệu"), ("coc_su", "coc_thuytinh", "sứ vẽ tay > thủy tinh thường"),
    ("bat_gom", "bat_melamine", "gốm > melamine"), ("thot_nghien", "thot_nhua", "gỗ nghiến > nhựa"),
    ("ban_occho", "ban_thong", "gỗ óc chó > gỗ thông"), ("ghe_may", "ghe_nhua", "mây > nhựa"),
    ("nen_daunanh", "nen_parafin", "sáp đậu nành > parafin"), ("tranh_theu", "tranh_canvas", "thêu tay > in canvas"),
    ("gio_coi", "gio_nhua", "cói đan tay > nhựa"),
    ("ip17pm", "ip17p", "Pro Max > Pro"), ("ip17p", "ip17", "Pro > thường"), ("ss_s25u", "ss_a17", "S25 Ultra > A17"),
    ("airpods", "tainghe_bt", "AirPods > không thương hiệu"), ("anker", "sac_noname", "Anker > không thương hiệu"),
    ("chuot_logi", "chuot_noname", "Logitech > không thương hiệu"), ("kcn_anessa", "kcn_noname", "Anessa > không thương hiệu"),
    ("ip17pm", "op_ip17", "máy > ốp lưng của máy"),
]


def run_one(idx, db, title, material):
    t0 = time.time()
    p = parse_seller_input(title, material)
    q = p.pricing_query + (f" {material}" if material else "")
    est = idx.estimate(q)
    crawled = False
    if CRAWL and (not est.usable or est.confidence == "low"):
        term = " ".join(idx.model_signature(p.clean_title)) or p.clean_title
        if fetch_on_demand(db, term):
            crawled = True
            idx.invalidate_market()
            idx.refresh_market(db)
            est = idx.estimate(q)
    r = pricing_from_comparables(est)
    price = r.suggested_price * (p.quantity if r.suggested_price else 1)
    return {
        "title": title, "clean": p.clean_title, "query": q, "qty": p.quantity, "condition": p.condition,
        "price": price, "low": r.suggested_range.low * p.quantity, "high": r.suggested_range.high * p.quantity,
        "confidence": est.confidence, "n": est.n_used, "product": est.detected_product,
        "match_note": est.match_note, "crawled": crawled, "issues": p.issues,
        "comps": [(c.source, int(c.price), c.title[:70]) for c in est.comparables[:4]],
        "secs": round(time.time() - t0, 1),
    }


def main():
    db = _get_data_db()
    idx = ComparableIndex.get()
    idx.refresh_market(db)
    idx.refresh_live(_get_live_db())
    res = {}
    for code, title, mat in PRODUCTS:
        res[code] = run_one(idx, db, title, mat)
        r = res[code]
        print(f"{code:15} {r['confidence']:6} {r['price']:>13,}  n={r['n']:2} {'(cào)' if r['crawled'] else '     '} | {r['product']}", flush=True)
    pairs = []
    for a, b, why in PAIRS:
        pa, pb = res[a]["price"], res[b]["price"]
        status = "THIẾU GIÁ" if not pa or not pb else ("ĐÚNG" if pa >= pb else "SAI")
        pairs.append({"a": a, "b": b, "why": why, "pa": pa, "pb": pb, "status": status})
    OUT.write_text(json.dumps({"results": res, "pairs": pairs}, ensure_ascii=False, indent=1), encoding="utf-8")
    n = len(res)
    priced = sum(1 for r in res.values() if r["price"])
    print(f"\nCó giá: {priced}/{n} | tin cậy: " + ", ".join(
        f"{c}={sum(1 for r in res.values() if r['confidence'] == c)}" for c in ("high", "medium", "low", "none")))
    for s in ("ĐÚNG", "SAI", "THIẾU GIÁ"):
        print(f"Cặp {s}: {sum(1 for p in pairs if p['status'] == s)}/{len(pairs)}")
    for p in pairs:
        if p["status"] != "ĐÚNG":
            print(f"   {p['status']:9} {p['why']:32} {p['a']}={p['pa']:,} vs {p['b']}={p['pb']:,}")


if __name__ == "__main__":
    main()
