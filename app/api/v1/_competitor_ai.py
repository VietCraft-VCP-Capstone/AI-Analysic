import json
import math
import re
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy.sparse import hstack
from sklearn.cluster import KMeans
from sklearn.decomposition import PCA
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import normalize

from app.api.v1._competitor_subkind import LOAI_NHO, bat, nhan_cua
from app.api.v1._materials import chuan_hoa, tap_chuan

# Hai ngưỡng đo trên 17.000 tin Shopee chưa dùng để chỉnh (22/10/2026), đáp án là nhãn "cùng sản phẩm":
NGUONG_GIONG = 0.15         # liệt kê đối thủ: bắt được 79% hàng cùng sản phẩm trong top 5
NGUONG_GAN_NHU_Y_HET = 0.35 # từ mức này 73% đúng là cùng sản phẩm (ngưỡng F1 cao nhất)
NGUONG_KHONG_LY_DO = 0.35   # không có từ hiếm nào chung thì phải giống tới mức này mới tính
SO_DOI_THU = 5
SO_SHOP_GOI_Y = 10           # đủ dư để FE bỏ shop đã theo dõi mà vẫn còn 3 shop
# Giá đề xuất: chọn trên Amazon Handmade 2023 (KIEM_CHUNG_AI/RESULT_AMAZON_PRICE_SUGGESTION.md), sai số trung vị 26,8% -> 17,8%.
K_GIA = 12
TOI_THIEU_GIA = 3
TRON_GIA = 2                 # càng nhiều đối thủ trực tiếp thì càng tin giá của họ hơn mặt bằng cùng loại
TRAN_GIONG_GIA = 0.3        # độ giống trung bình từ mức này thì tin hẳn giá đối thủ trực tiếp
TRONG_SO_KY_TU = 0.6        # cụm ký tự giúp bắt "tshirt"/"t-shirt" nhưng không được lấn từ
TRONG_SO_MO_TA = 0.5        # mô tả hay là văn mẫu của shop nên nhẹ hơn tên
TAN_SUAT_LY_DO = 0.5        # từ có ở từ nửa số sản phẩm CÙNG LOẠI trở lên là từ chung của loại, không làm lý do
CACHE_GIAY = 300
Z_TANG_TOC = 3.5            # modified z của Iglewicz–Hoaglin (NIST 1.3.5.17); chọn trên Olist 2017 (báo nhầm ≤ 2%), chấm 2018: báo nhầm 1,15%, 54% cảnh báo đúng (05/12, có điều kiện hơn tuần liền trước)
TUAN_TOI_THIEU = 4
LANG_GIENG_TAG = 10
TOI_THIEU_SHOP_NHOM = 6
K_NHOM_TOI_DA = 5           # máy chọn k = 2..mức này theo silhouette; đo trên Olist: giới hạn 4 hoặc 3 không làm nhóm ổn định hơn
SILHOUETTE_RO = 0.25        # dưới mức này các nhóm chồng lên nhau, chỉ nên đọc để tham khảo
TRON_TAG = 0.7              # lai 0,7/0,3 gợi ý lại đúng nhiều nhất trên dữ liệu thử

# Từ quảng cáo và hư từ: có mặt ở mọi sản phẩm nên chỉ làm nhiễu độ giống.
TU_BO = set("""
cấp giá rẻ freeship chính hãng hot trend sale giảm new đẹp chất lượng siêu ship tốt nhất sản phẩm shop mua bán hàng
và với của các những cho là có không một trong được để từ này khi sẽ đã rất nhiều hơn thì mà nên
""".split())


def bo_dau(s: Any) -> str:
    s = unicodedata.normalize("NFD", str(s or "").lower().replace("đ", "d"))
    return "".join(c for c in s if unicodedata.category(c) != "Mn")


def _tach(s: Any) -> List[str]:
    """Giữ dấu: "đeo" và "đèo", "cung" và "cũng" là các từ khác nhau."""
    s = unicodedata.normalize("NFC", str(s or "").lower())
    return [t for t in re.findall(r"\w+", s) if len(t) >= 2 and t not in TU_BO]


def _nap_dong_nghia() -> Tuple[Optional[re.Pattern], Dict[str, str]]:
    """competitor_synonyms.json {từ chuẩn: [cách gọi khác]} -> một mẫu khớp nguyên cụm, cụm dài thử trước."""
    chuan = lambda s: unicodedata.normalize("NFC", s.lower())  # noqa: E731
    tu = json.loads(Path(__file__).with_name("competitor_synonyms.json").read_text("utf-8"))
    ve = {chuan(v): chuan(k) for k, vs in tu.items() for v in vs}
    assert len(ve) == sum(map(len, tu.values())) and not set(ve) & {chuan(k) for k in tu}, "từ điển đồng nghĩa trùng hoặc vòng"
    mau = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(v) for v in sorted(ve, key=len, reverse=True)) + r")(?!\w)") if ve else None
    return mau, ve


_MAU_DONG_NGHIA, _VE_TU_CHUAN = _nap_dong_nghia()


def dong_nghia(s: Any) -> str:
    """Cách gọi khác về một từ ("áo phông" -> "áo thun") để TF-IDF thấy là cùng chữ; chỉ cụm không nhập nhằng."""
    if not bat():               # chung công tắc COMPETITOR_SUBKIND=0, để tắt vẫn về đúng bản cũ
        return s or ""
    s = unicodedata.normalize("NFC", str(s or "").lower())
    return _MAU_DONG_NGHIA.sub(lambda m: _VE_TU_CHUAN[m.group(0)], s) if _MAU_DONG_NGHIA else s


TACH_TRUONG = " | "


def _gram(doc: str) -> List[str]:
    """Từ và cặp từ, KHÔNG ghép xuyên qua ranh giới giữa các trường (tên | từ khoá | loại hàng)."""
    ra: List[str] = []
    for truong in doc.split(TACH_TRUONG):
        t = _tach(truong)
        ra += t + [f"{x} {y}" for x, y in zip(t, t[1:])]
    return ra


def truong(row: Dict[str, Any], ten_tag: Dict[str, str]) -> List[str]:
    """Tên nhân đôi (quan trọng nhất), từng từ khoá (tên có dấu), từng chất liệu (tên chuẩn nếu nhận ra), loại hàng.
    Mô tả không qua từ điển đồng nghĩa: "dây chuyền sản xuất" trong mô tả không phải dây chuyền đeo cổ."""
    tag = [dong_nghia(ten_tag.get(t) or str(t).replace("-", " ")) for t in row.get("tags") or []]
    cl = [" ".join(chuan_hoa(m)) or str(m) for m in row.get("materials") or []]
    return [dong_nghia(row.get("title"))] * 2 + tag + cl + [dong_nghia(row.get("product_type_name"))]


def _tfidf(docs: List[str], **kw):
    """TF-IDF; None khi không có từ nào (vd mọi sản phẩm đều chưa có mô tả)."""
    try:
        return TfidfVectorizer(sublinear_tf=True, **kw).fit(docs)
    except ValueError:
        return None


class MayGiong:
    """Độ giống nội dung: TF-IDF tên + từ khoá (mô tả nhẹ hơn, thêm cụm ký tự của tên), cosine, chỉ so cùng loại hàng."""

    def __init__(self, dong: Sequence[Dict[str, Any]], mo_ta: Optional[Dict[str, str]] = None,
                 ten_tag: Optional[Dict[str, str]] = None):
        mo_ta, ten_tag = mo_ta or {}, ten_tag or {}
        self.dong = list(dong)
        self.vi_tri = {r["listing_id"]: i for i, r in enumerate(self.dong)}
        self.loai_nho = nhan_cua(self.dong, mo_ta)
        ten = [TACH_TRUONG.join(truong(r, ten_tag)) for r in self.dong]
        mt = [(mo_ta.get(r["listing_id"]) or "")[:300] for r in self.dong]
        ky_tu = [bo_dau(r.get("title")) for r in self.dong]      # bỏ dấu riêng ở đây để bắt tên gõ không dấu
        self.vec_tu = _tfidf(ten, analyzer=_gram)
        if self.vec_tu is None:
            self.x = None
            return
        self.x_tu = self.vec_tu.transform(ten)
        phan = [self.x_tu]
        for vec, docs, trong_so in ((_tfidf(mt, analyzer=_gram), mt, TRONG_SO_MO_TA),
                                    (_tfidf(ky_tu, analyzer="char_wb", ngram_range=(3, 5)), ky_tu, TRONG_SO_KY_TU)):
            if vec is not None:
                phan.append(vec.transform(docs) * trong_so)
        self.x = normalize(hstack(phan).tocsr())
        self.ten_tu = self.vec_tu.get_feature_names_out()
        self.loai_tu = {t for r in self.dong for t in _tach(dong_nghia(r.get("product_type_name")))}
        co = (self.x_tu > 0).astype(float)
        theo_loai: Dict[Any, List[int]] = {}
        for i, r in enumerate(self.dong):
            theo_loai.setdefault(r.get("product_type_id"), []).append(i)
        self.hiem = {l: np.asarray(co[idx].mean(axis=0)).ravel() < TAN_SUAT_LY_DO for l, idx in theo_loai.items()}
        self.cl = [tap_chuan(r.get("materials")) for r in self.dong]

    def khac_chat_lieu(self, i: int, j: int) -> bool:
        """Cả hai có chất liệu nhận ra được mà không chung tên chuẩn nào; một bên chưa ghi hoặc không nhận ra thì không kết luận."""
        return bool(self.cl[i]) and bool(self.cl[j]) and not (self.cl[i] & self.cl[j])

    def _ly_do(self, i: int, j: int, k: int = 3) -> List[str]:
        """Các từ hiếm hai sản phẩm cùng có; bỏ tên loại hàng vì cùng loại là điều kiện so, không phải lý do."""
        chung = self.x_tu[i].multiply(self.x_tu[j]).tocoo()
        hiem = self.hiem[self.dong[i].get("product_type_id")]
        xep = sorted(((v, c) for v, c in zip(chung.data, chung.col) if hiem[c]), reverse=True)
        ra: List[str] = []
        for _, c in xep:
            f = " ".join(t for t in self.ten_tu[c].split() if t not in self.loai_tu)
            ft = set(f.split())
            if not ft:
                continue
            if any(ft <= set(r.split()) for r in ra):     # đã có cặp từ chứa từ này
                continue
            ra = [r for r in ra if not set(r.split()) <= ft]
            ra.append(f)
            if len(ra) == k:
                break
        return ra

    def _cung_loai(self, i: int, j: int) -> List[str]:
        nho = self.loai_nho[i]
        return [f"cùng loại: {LOAI_NHO[self.dong[i]['product_type_name']][nho]['ten']}"] if nho and nho == self.loai_nho[j] else []

    def lang_gieng(self, listing_id: str, k: int, nguong: float = NGUONG_GIONG,
                   loc_chat_lieu: bool = True, loc_loai_nho: bool = True) -> List[Tuple[int, float]]:
        """k sản phẩm giống nhất CÙNG LOẠI HÀNG, khác shop, không khác chất liệu (nếu loc_chat_lieu), đạt ngưỡng.
        Hai bên đều có loại nhỏ (nếu loc_loai_nho) thì chỉ cần cùng loại nhỏ, bỏ ngưỡng và luật từ hiếm."""
        i = self.vi_tri.get(listing_id)
        if i is None or self.x is None:
            return []
        loai = self.dong[i].get("product_type_id")
        nho = self.loai_nho[i] if loc_loai_nho else None
        sim = (self.x @ self.x[i].T).toarray().ravel()
        ung = sorted(((float(sim[j]), j) for j, r in enumerate(self.dong)
                      if j != i and r.get("product_type_id") == loai
                      and r["shop_id"] != self.dong[i]["shop_id"]
                      and (nho == self.loai_nho[j] if nho and self.loai_nho[j] else sim[j] >= nguong)
                      and not (loc_chat_lieu and self.khac_chat_lieu(i, j))), reverse=True)
        # Đối thủ trực tiếp phải có điểm chung có nghĩa, không chỉ giống nhau ở văn mẫu mô tả.
        return [(j, s) for s, j in ung if (nho and self.loai_nho[j]) or s >= NGUONG_KHONG_LY_DO or self._ly_do(i, j, 1)][:k]

    def khop_nhat(self, listing_id: str, shop_id: str) -> Tuple[Optional[int], float]:
        """Sản phẩm cùng loại của shop_id giống listing_id nhất; như lang_gieng, bỏ hàng khác chất liệu hoặc khác loại nhỏ."""
        i = self.vi_tri.get(listing_id)
        if i is None or self.x is None:
            return None, 0.0
        loai, nho = self.dong[i].get("product_type_id"), self.loai_nho[i]
        sim = (self.x @ self.x[i].T).toarray().ravel()
        s, j = max(((float(sim[j]), j) for j, r in enumerate(self.dong)
                    if r["shop_id"] == shop_id and r.get("product_type_id") == loai and not self.khac_chat_lieu(i, j)
                    and not (nho and self.loai_nho[j] and self.loai_nho[j] != nho)), default=(0.0, None))
        return j, s

    def ly_do_khong_khop(self, listing_id: str, shop_id: str) -> Optional[str]:
        """khop_nhat không ra mẫu nào thì vì sao: "material" / "subkind" = có bán cùng loại nhưng khác chất liệu / loại nhỏ; None = chưa bán loại này."""
        i = self.vi_tri.get(listing_id)
        if i is None or self.x is None:
            return None
        loai = self.dong[i].get("product_type_id")
        cung = [j for j, r in enumerate(self.dong) if r["shop_id"] == shop_id and r.get("product_type_id") == loai]
        if not cung:
            return None
        return "material" if any(self.khac_chat_lieu(i, j) for j in cung) else "subkind"

    def giong_nhat(self, listing_id: str, shop_id: str) -> float:
        """Độ giống cao nhất với một sản phẩm bất kỳ của shop_id, không bó cùng loại."""
        i = self.vi_tri.get(listing_id)
        if i is None or self.x is None:
            return 0.0
        sim = (self.x @ self.x[i].T).toarray().ravel()
        return max((float(sim[j]) for j, r in enumerate(self.dong) if r["shop_id"] == shop_id), default=0.0)

    def doi_thu_truc_tiep(self, listing_id: str, k: int = SO_DOI_THU) -> List[Dict[str, Any]]:
        i = self.vi_tri.get(listing_id)
        return [{
            "product_id": self.dong[j]["listing_id"],
            "shop_id": self.dong[j]["shop_id"],
            "shop_name": self.dong[j].get("shop_name"),
            "title": self.dong[j].get("title"),
            "price_vnd": self.dong[j].get("price_vnd"),
            "est_sales_90d": self.dong[j].get("est_sales_90d") or 0,
            "similarity": round(s, 3),
            "near_identical": s >= NGUONG_GAN_NHU_Y_HET,
            "reasons": self._ly_do(i, j) or self._cung_loai(i, j),
            "materials": self.dong[j].get("materials") or [],
        } for j, s in self.lang_gieng(listing_id, k)]


def _phan_vi_trong_so(gia: np.ndarray, w: np.ndarray, q: float) -> float:
    thu_tu = np.argsort(gia)
    g, ww = gia[thu_tu], w[thu_tu]
    tich = np.cumsum(ww) - ww / 2
    return float(np.interp(q * ww.sum(), tich, g))


def gia_de_xuat(may: MayGiong, listing_id: str, k: int = K_GIA) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Giá của đối thủ trực tiếp (kNN theo độ giống), pha với mặt bằng cùng loại theo độ tin cậy.
    Trả (kết quả, lý do nếu không có)."""
    i = may.vi_tri.get(listing_id)
    # Không lọc chất liệu: trên Amazon lọc không làm giá sát hơn (chênh 0,0 điểm) mà bớt mẫu; chất liệu đã nằm trong TF-IDF.
    # Không lọc loại nhỏ: trên 12 sản phẩm thật sai số giá trung vị +1,7 điểm, CI 95% [-1,3; +4,4], chưa chứng minh không tệ hơn.
    lg = [(j, s) for j, s in may.lang_gieng(listing_id, k, loc_chat_lieu=False, loc_loai_nho=False) if may.dong[j].get("price_vnd")]
    if i is None or len(lg) < TOI_THIEU_GIA:
        return None, (f"Mới tìm được {len(lg)} sản phẩm đủ giống cùng loại trên sàn, "
                      f"cần ít nhất {TOI_THIEU_GIA} để AI tính giá đối thủ trực tiếp")
    gia = np.array([float(may.dong[j]["price_vnd"]) for j, _ in lg])
    sim = np.array([s for _, s in lg])
    cung_loai = np.array([float(r["price_vnd"]) for r in may.dong
                          if r.get("product_type_id") == may.dong[i].get("product_type_id")
                          and r["shop_id"] != may.dong[i]["shop_id"] and r.get("price_vnd")])
    # Amazon: chỉ kNN thì khoảng quá hẹp (giá thật nằm trong 40%); pha nhẹ với cùng loại giữ khoảng chứa ~48%.
    a =len(lg) / (len(lg) + TRON_GIA) * min(1.0, float(sim.mean()) / TRAN_GIONG_GIA)
    tron = lambda q: int(round((a * _phan_vi_trong_so(gia, sim, q) + (1 - a) * float(np.quantile(cung_loai, q))) / 1000) * 1000)
    giua, thap, cao = tron(0.5), tron(0.25), tron(0.75)
    # Sai số trung vị trên Amazon: cao 6,8%, vừa 18,7%, thấp 32,1%.
    tin = "high" if len(lg) >= 6 and sim.mean() >= 0.35 else "medium" if sim.mean() >= 0.2 else "low"
    return {
        "suggested_vnd": giua,
        "low_vnd": min(thap, giua),
        "high_vnd": max(cao, giua),
        "confidence": tin,
        "rival_weight": round(a, 2),
        "n_neighbors": len(lg),
        "avg_similarity": round(float(sim.mean()), 3),
        "rival_price_min_vnd": int(gia.min()),
        "rival_price_max_vnd": int(gia.max()),
        "neighbors": [{
            "product_id": may.dong[j]["listing_id"],
            "shop_name": may.dong[j].get("shop_name"),
            "title": may.dong[j].get("title"),
            "price_vnd": may.dong[j]["price_vnd"],
            "est_sales_90d": may.dong[j].get("est_sales_90d") or 0,
            "similarity": round(s, 3),
        } for j, s in lg],
        "method": "knn-tfidf-blend",
    }, None


def shop_canh_tranh_nhat(may: MayGiong, cua_toi: Sequence[str], k: int = 3) -> List[Dict[str, Any]]:
    """Shop xuất hiện nhiều nhất trong đối thủ trực tiếp của các sản phẩm của tôi."""
    gom: Dict[str, Dict[str, Any]] = {}
    for pid in cua_toi:
        for j, s in may.lang_gieng(pid, SO_DOI_THU):
            r = may.dong[j]
            g = gom.setdefault(r["shop_id"], {"shop_id": r["shop_id"], "shop_name": r.get("shop_name"),
                                              "overlap": 0, "best_similarity": 0.0, "_sp": set()})
            g["_sp"].add(pid)
            g["best_similarity"] = max(g["best_similarity"], round(s, 3))
    for g in gom.values():
        g["my_product_ids"] = sorted(g.pop("_sp"))
        g["overlap"] = len(g["my_product_ids"])
    return sorted(gom.values(), key=lambda g: (-g["overlap"], -g["best_similarity"]))[:k]


def shop_nen_theo_doi(may: MayGiong, dm_cua_sp: Dict[str, str], k: int = SO_SHOP_GOI_Y) -> Dict[str, Any]:
    """Shop nên theo dõi trên mọi sản phẩm của tôi ("all") và trong từng danh mục; mỗi shop ghi danh mục bị trùng."""
    theo_dm: Dict[str, List[str]] = defaultdict(list)
    for pid, dm in dm_cua_sp.items():
        theo_dm[dm].append(pid)
    ra = {"all": shop_canh_tranh_nhat(may, list(dm_cua_sp), k),
          "by_category": {dm: shop_canh_tranh_nhat(may, ids, k) for dm, ids in theo_dm.items()}}
    for ds in [ra["all"], *ra["by_category"].values()]:
        for s in ds:
            s["categories"] = sorted({dm_cua_sp[p] for p in s["my_product_ids"]})
    return ra


_CACHE: Dict[str, Any] = {"khoa": None, "luc": 0.0, "may": None}


def may_giong(dong: Sequence[Dict[str, Any]], doc_mo_ta, doc_ten_tag) -> MayGiong:
    """Dựng lại máy khi tập sản phẩm đổi hoặc quá CACHE_GIAY. doc_mo_ta(ids) -> {id: mô tả}, doc_ten_tag(slugs) -> {slug: tên}."""
    # shortcut: cache trong RAM của một tiến trình, nhiều worker thì mỗi worker tự dựng; sàn lớn thì chuyển sang Redis.
    khoa = hash(tuple(sorted((r["listing_id"], r.get("title"), r.get("price_vnd"), r.get("est_sales_90d"),
                              tuple(r.get("materials") or ())) for r in dong)))
    if _CACHE["khoa"] != khoa or time.time() - _CACHE["luc"] > CACHE_GIAY:
        _CACHE.update(khoa=khoa, luc=time.time(), may=MayGiong(
            dong, doc_mo_ta([r["listing_id"] for r in dong]), doc_ten_tag({t for r in dong for t in r.get("tags") or []})))
    return _CACHE["may"]


def diem_de_doa(may: MayGiong, listing_id: str, shop_toi: str) -> Optional[Dict[str, Any]]:
    """Mức cạnh tranh từ hai sự thật, không hệ số tự đặt: độ giống (ngưỡng đã đo trên Shopee) và họ có rẻ hơn không.
    Cao = gần như trùng và rẻ hơn; vừa = gần như trùng, hoặc tương tự và rẻ hơn; còn lại là thấp."""
    i = may.vi_tri.get(listing_id)
    if i is None:
        return None
    j, s = may.khop_nhat(listing_id, shop_toi)
    gia_ho = may.dong[i].get("price_vnd")
    gia_toi = may.dong[j].get("price_vnd") if j is not None else None
    lech = round((gia_toi - gia_ho) / gia_toi * 100) if gia_ho and gia_toi else None   # > 0: họ rẻ hơn (% như trên trang)
    trung, re = s >= NGUONG_GAN_NHU_Y_HET, (lech or 0) > 0
    return {
        "level": "high" if trung and re else "medium" if trung or (re and s >= NGUONG_GIONG) else "low",
        "similarity": round(s, 3),
        "near_identical": trung,
        "matched_product_id": may.dong[j]["listing_id"] if j is not None else None,
        "matched_title": may.dong[j].get("title") if j is not None else None,
        "unmatched_reason": may.ly_do_khong_khop(listing_id, shop_toi) if j is None else None,
        "price_gap_pct": lech,
    }


def thu_tu_de_doa(th: Optional[Dict[str, Any]]) -> Tuple[int, float, int]:
    """Mức cao trước; cùng mức thì giống hơn trước, rồi rẻ hơn nhiều hơn trước."""
    th = th or {}
    return ({"high": 0, "medium": 1, "low": 2}.get(th.get("level"), 3), -(th.get("similarity") or 0),
            -(th.get("price_gap_pct") or 0))


def tang_dot_bien(tuan: Dict[str, List[float]]) -> List[Dict[str, Any]]:
    """Shop có tuần gần nhất bán vượt hẳn các tuần trước và hơn tuần liền trước: z-score bền (trung vị, MAD), tối thiểu TUAN_TOI_THIEU tuần có đơn."""
    ra = []
    for sid, xs in tuan.items():
        truoc, cuoi = np.array(xs[:-1], dtype=float), float(xs[-1])
        if (truoc > 0).sum() < TUAN_TOI_THIEU:
            continue
        giua = float(np.median(truoc))
        do_lech = 1.4826 * float(np.median(np.abs(truoc - giua))) or max(1.0, 0.5 * giua)
        z = (cuoi - giua) / do_lech
        # Phải hơn cả tuần liền trước: đang giảm từ đỉnh thì không gọi là tăng, dù còn cao hơn mức thường.
        if z >= Z_TANG_TOC and cuoi >= giua + 3 and cuoi > truoc[-1]:
            ra.append({"shop_id": sid, "last_week": int(cuoi), "baseline": round(giua, 1),
                       "ratio": round(cuoi / giua, 1) if giua else None, "z": round(z, 1),
                       # Ngưỡng báo, để FE vẽ biểu đồ kiểm soát: vượt mức này mới gọi là bán vọt.
                       "threshold": round(giua + Z_TANG_TOC * do_lech, 1)})
    return sorted(ra, key=lambda x: -x["z"])


def tron_diem_tag(knn: Dict[str, float], pho_bien: Dict[str, float]) -> Dict[str, float]:
    """Gợi ý lai: TRON_TAG phần theo sản phẩm giống + phần còn lại theo độ phổ biến cùng loại (mỗi phần chuẩn về 0–1)."""
    mk, mp = max(knn.values(), default=0), max(pho_bien.values(), default=0)
    return {t: TRON_TAG * (knn.get(t, 0) / mk if mk else 0) + (1 - TRON_TAG) * (pho_bien.get(t, 0) / mp if mp else 0)
            for t in set(knn) | set(pho_bien)}


def goi_y_tu_khoa(may: MayGiong, listing_id: str, toi_da: int = 5) -> List[Dict[str, Any]]:
    """Từ khoá sản phẩm chưa có: ưu tiên từ khoá của sản phẩm giống (và bán được), bù bằng độ phổ biến cùng loại."""
    i = may.vi_tri.get(listing_id)
    if i is None:
        return []
    r0 = may.dong[i]
    toi = set(r0.get("tags") or [])
    ban_toi = r0.get("est_sales_90d") or 0
    knn: Counter = Counter()
    dung: Counter = Counter()
    hon: Counter = Counter()
    for j, s in may.lang_gieng(listing_id, LANG_GIENG_TAG):
        ban = may.dong[j].get("est_sales_90d") or 0
        for t in set(may.dong[j].get("tags") or []) - toi:
            knn[t] += s * (1 + math.log1p(ban))
            dung[t] += 1
            hon[t] += ban > ban_toi
    pho_bien = Counter(t for r in may.dong if r.get("product_type_id") == r0.get("product_type_id")
                       and r["shop_id"] != r0["shop_id"] for t in set(r.get("tags") or []) - toi)
    diem = tron_diem_tag(knn, pho_bien)
    ra = [{"tag_id": t, "score": round(v, 3), "used_by": dung[t], "better_sellers": hon[t], "popular_in_type": pho_bien[t]}
          for t, v in diem.items()]
    return sorted(ra, key=lambda x: (-x["score"], x["tag_id"]))[:toi_da]


# (khoá, tên, nhãn khi cao hơn mặt bằng, nhãn khi thấp hơn). Đã bỏ "độ rộng giá" và "số loại hàng": hai thứ này
# chỉ nói shop bán một hay nhiều loại, lấn hết các thông số khác (đo trên dữ liệu thử).
DAC_DIEM = [
    ("gia", "Giá trung bình", "Giá cao", "Giá mềm"),
    ("sao", "Điểm đánh giá", "Đánh giá cao", "Đánh giá thấp"),
    ("phan_hoi", "Thời gian trả lời (phút)", "Trả lời chậm", "Trả lời nhanh"),
    ("so_sp", "Số sản phẩm", "Nhiều mẫu", "Ít mẫu"),
    ("doanh_so", "Doanh thu 90 ngày", "Bán chạy", "Bán chậm"),
]
_LOG = {"gia", "so_sp", "doanh_so"}          # lệch phải mạnh, lấy log trước khi chuẩn hoá
# Chiều nên học theo nhóm bán tốt: +1 nhiều hơn là tốt, -1 ít hơn là tốt, 0 chỉ để biết (giá). Doanh thu là kết quả, không nêu.
NEN_HOC = {"sao": 1, "phan_hoi": -1, "so_sp": 1, "gia": 0}


def nhom_chien_luoc(tho: Dict[str, Dict[str, Any]], phan_hoi: Dict[str, Optional[float]],
                    shop_toi: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """KMeans trên thông số từng shop (chuẩn hoá z), chọn k theo silhouette, PCA 2 chiều để vẽ.
    tho[sid] = {n, ten, gia[], sao[], loai{}, dt} như F33 dựng; phan_hoi[sid] = phút hoặc None (chưa đo)."""
    sids = [sid for sid, t in tho.items() if t["gia"]]
    if len(sids) < TOI_THIEU_SHOP_NHOM or shop_toi not in sids:
        return None, f"Danh mục mới có {len(sids)} shop có giá, cần ít nhất {TOI_THIEU_SHOP_NHOM} để AI chia nhóm chiến lược"
    tho_shop = {sid: {
        "gia": float(np.mean(tho[sid]["gia"])),
        "sao": float(np.mean(tho[sid]["sao"])) if tho[sid]["sao"] else np.nan,
        "phan_hoi": phan_hoi.get(sid) if phan_hoi.get(sid) is not None else np.nan,
        "so_sp": float(tho[sid]["n"]),
        "doanh_so": float(tho[sid]["dt"]),
    } for sid in sids}
    X = np.array([[tho_shop[sid][k] for k, *_ in DAC_DIEM] for sid in sids])
    dung = []                                   # thông số có số và khác nhau giữa các shop
    for c, (k, *_) in enumerate(DAC_DIEM):
        cot = X[:, c]
        if np.isnan(cot).all():
            continue
        cot = np.where(np.isnan(cot), np.nanmedian(cot), cot)     # chưa đo thì coi như mức giữa
        X[:, c] = np.log1p(cot) if k in _LOG else cot
        if X[:, c].std() > 0:
            dung.append(c)
    if len(dung) < 2:
        return None, "Các shop trong danh mục gần như giống hệt nhau về giá, số mẫu và đánh giá, chưa chia nhóm được"
    Z = (X[:, dung] - X[:, dung].mean(axis=0)) / X[:, dung].std(axis=0)
    tot = None
    for k in range(2, min(K_NHOM_TOI_DA, len(sids) - 1) + 1):
        km = KMeans(n_clusters=k, n_init=10, random_state=0).fit(Z)
        if len(set(km.labels_)) < 2:
            continue
        sc = float(silhouette_score(Z, km.labels_))
        if tot is None or sc > tot[0]:
            tot = (sc, km)
    if tot is None:
        return None, "Chưa tách được các shop thành nhóm"
    sil, km = tot
    nhan_nhom: List[str] = []
    for tam in km.cluster_centers_:
        thu_tu = np.argsort(-np.abs(tam))
        mo_ta = [DAC_DIEM[dung[c]][2] if tam[c] > 0 else DAC_DIEM[dung[c]][3] for c in thu_tu]
        nhan = " – ".join(mo_ta[:2])
        if nhan in nhan_nhom:
            nhan = " – ".join(mo_ta[:3])
        nhan_nhom.append(nhan)
    pca = PCA(n_components=min(2, len(dung))).fit(Z)
    toa_do = pca.transform(Z)
    # Dấu của trục PCA là tuỳ ý: lật sao cho thông số chính của trục tăng về bên phải/lên trên, để nhãn "nhiều hơn →" đúng.
    chinh = [int(np.argmax(np.abs(v))) for v in pca.components_]
    for c, j in enumerate(chinh):
        if pca.components_[c][j] < 0:
            toa_do[:, c] *= -1
    truc = [DAC_DIEM[dung[j]][1] for j in chinh]
    nhom_cua = {sid: int(km.labels_[i]) for i, sid in enumerate(sids)}
    co_ban = any(tho_shop[sid]["doanh_so"] > 0 for sid in sids)
    def _tb(g, k):
        v = [tho_shop[sid][k] for sid in sids if nhom_cua[sid] == g and not np.isnan(tho_shop[sid][k])]
        return float(np.mean(v)) if v else None      # cả nhóm chưa có số (vd chưa có đánh giá)
    tb = {g: {k: _tb(g, k) for k, *_ in DAC_DIEM} for g in range(len(nhan_nhom))}
    toi_g = nhom_cua[shop_toi]
    tot_g = max(tb, key=lambda g: tb[g]["doanh_so"]) if co_ban else None
    khoang_cach = []
    if tot_g is not None and tot_g != toi_g:
        lech = km.cluster_centers_[tot_g] - Z[sids.index(shop_toi)]
        for c in np.argsort(-np.abs(lech)):
            k, ten = DAC_DIEM[dung[c]][0], DAC_DIEM[dung[c]][1]
            chieu = NEN_HOC.get(k)
            if (chieu is None or abs(lech[c]) < 0.5 or np.isnan(tho_shop[shop_toi][k]) or tb[tot_g][k] is None
                    or (chieu and np.sign(tb[tot_g][k] - tho_shop[shop_toi][k]) != chieu)):
                continue
            khoang_cach.append({"feature": k, "name": ten, "mine": round(tho_shop[shop_toi][k], 2),
                                "theirs": round(tb[tot_g][k], 2)})
            if len(khoang_cach) == 3:
                break
    return {
        "k": len(nhan_nhom),
        "silhouette": round(sil, 2),
        "clear": sil >= SILHOUETTE_RO,
        "features": [DAC_DIEM[c][1] for c in dung],
        "axes": {"x": truc[0], "y": truc[1] if len(truc) > 1 else None},
        "groups": [{"id": g, "label": nhan_nhom[g], "size": sum(1 for sid in sids if nhom_cua[sid] == g),
                    "avg_price_vnd": int(tb[g]["gia"]), "avg_revenue_90d_vnd": int(tb[g]["doanh_so"])}
                   for g in range(len(nhan_nhom))],
        "points": [{"shop_id": sid, "shop_name": tho[sid].get("ten"), "x": round(float(toa_do[i][0]), 3),
                    "y": round(float(toa_do[i][1]), 3) if toa_do.shape[1] > 1 else 0.0,
                    "group": nhom_cua[sid], "me": sid == shop_toi} for i, sid in enumerate(sids)],
        "my_group": toi_g,
        "best_group": tot_g,
        "gaps": khoang_cach,
        "method": "kmeans-pca",
    }, None
