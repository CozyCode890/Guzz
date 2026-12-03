"""
quota.py
So theo doi luot dung va han muc cua tung model Google AI (chi dung thu vien chuan).

    - dem yeu cau / token trong ngay cua tung model (ngay tinh theo gio My - Thai Binh
      Duong, vi Google tinh lai han muc ngay luc 0h gio do = 14h hoac 15h gio Viet Nam);
    - khoa model da cham han muc, dang qua tai, hay khong ton tai, kem thoi diem mo lai;
    - nho han muc Google bao trong loi 429 ("limit: 25") de lan sau tu khoa truoc;
    - trang thai cho hien tai (dang cho han muc token/phut, hay moi model deu khoa);
    - lich su su kien (khoa, mo khoa, doi model, loi) cho trang Han muc cua app.

Du lieu luu trong su_dung.json o thu muc dung chung (xem common_paths.py): Guzz,
GoogleAITranscribe va Header dung key khac nhau nhung chung mot tai khoan Google, ma
Google dem han muc theo tai khoan nen han muc la mot - model bi khoa o app nay thi app
kia cung phai tranh. Khoa theo ngay vi vay con nguyen khi mo lai app.

Trong mot app: luong chuyen doi ghi, giao dien doc, moi ham deu giu khoa (RLock).
Giua cac app: moi lan sua la mot giao dich - gianh khoa file (su_dung.json.khoa), doc
lai file (app kia co the vua ghi), sua, ghi, nha khoa. Luc doc thi so van tay file
(mtime + co), khac di la doc lai, nen giao dien thay ngay viec app kia vua lam.
"""

from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, time as time_of_day, timedelta, timezone

log = logging.getLogger("Guzz")

FILENAME = "su_dung.json"
MERGED_SUFFIX = ".da_gop"      # ten file su_dung.json cu sau khi da gop vao file chung
LOCK_TIMEOUT_SEC = 5.0         # cho toi da bao lau de gianh khoa file, qua thi ghi luon

# File vua duoc ghi trong ngan nay giay thi khong tin van tay (mtime + co) nua ma doc
# that. Do: 300 lan ghi lien tiep cung co chu -> 15% lan co mtime trung y lan truoc, vi
# dong ho he thong khong nhuyen bang toc do ghi. Qua nguong nay thi mtime chac chan da
# on dinh, moi thay doi sau do deu lam mtime nhay.
FINGERPRINT_GRACE_SEC = 2.0

# Ly do khoa model
LOCK_DAILY_QUOTA = "han_muc_ngay"            # Google bao 429 het han muc trong ngay
LOCK_MINUTE_QUOTA = "han_muc_phut"           # 429 van con sau khi da thu lai (han muc theo phut)
LOCK_REACHED_DAILY = "cham_han_muc_ngay"     # app tu dem du so yeu cau/ngay, khoa truoc khi bi 429
LOCK_OVERLOADED = "qua_tai"                  # HTTP 5xx (high demand, unavailable)
LOCK_NOT_FOUND = "khong_ton_tai"             # HTTP 404: key khong dung duoc model nay

# Loai su kien trong lich su
EVENT_LOCK = "khoa"
EVENT_UNLOCK = "mo_khoa"
EVENT_LOCK_EXPIRED = "het_khoa"
EVENT_SWITCH_MODEL = "doi_model"
EVENT_ERROR = "loi"
EVENT_LEARN_LIMIT = "hoc_han_muc"
EVENT_WAIT = "cho"

QUOTA_FIELDS = ("tpm", "rpm", "rpd")


# --------------------------------------------------------------------------
#  KHOA FILE GIUA CAC TIEN TRINH
# --------------------------------------------------------------------------
# Ca ba app cung ghi mot su_dung.json, nen moi lan ghi deu phai:
# gianh khoa -> doc lai file -> sua -> ghi -> nha khoa. Khoa dat tren file rieng
# (su_dung.json.khoa) vi file du lieu bi thay the bang os.replace moi lan ghi.

try:
    import msvcrt

    def _try_lock(fd: int) -> bool:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(fd: int):
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass

except ImportError:     # khong phai Windows (chay thu tren Linux / macOS)
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(fd: int):
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass


@contextlib.contextmanager
def file_lock(path: str, wait_seconds: float = LOCK_TIMEOUT_SEC):
    """
    Gianh khoa doc quyen cho <duong_dan> (khoa nam o <duong_dan>.khoa). Cho toi da
    wait_seconds giay; van khong gianh duoc thi cu chay tiep - hong mot lan ghi con hon
    treo app. Tra ve True neu dang giu khoa that.
    """
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        fd = os.open(path + ".khoa", os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as e:
        log.debug("Khong mo duoc file khoa cua %s: %s", path, e)
        yield False
        return
    deadline = time.monotonic() + max(0.0, wait_seconds)
    acquired = _try_lock(fd)
    while not acquired and time.monotonic() < deadline:
        time.sleep(0.02)
        acquired = _try_lock(fd)
    if not acquired:
        log.debug("Cho khoa %s qua %.0f giay ma khong duoc, ghi luon.", path, wait_seconds)
    try:
        yield acquired
    finally:
        if acquired:
            _unlock(fd)
        os.close(fd)


# --------------------------------------------------------------------------
#  GIO MY - THAI BINH DUONG
# --------------------------------------------------------------------------

def _nth_sunday(year: int, month: int, day: int) -> date:
    month_start = date(year, month, 1)
    return month_start + timedelta(days=(6 - month_start.weekday()) % 7 + 7 * (day - 1))


def pacific_offset(utc: datetime) -> timedelta:
    """
    Do lech so voi UTC cua gio My - Thai Binh Duong tai thoi diem utc (naive, UTC).
    Gio mua he (PDT, -7) tu 2h Chu nhat thu hai thang 3 den 2h Chu nhat dau thang 11,
    con lai PST (-8). Tu tinh de khong can goi tzdata (Python embeddable tren Windows khong co).
    """
    start = datetime.combine(_nth_sunday(utc.year, 3, 2), time_of_day(10))   # 2h PST
    end = datetime.combine(_nth_sunday(utc.year, 11, 1), time_of_day(9))     # 2h PDT
    return timedelta(hours=-7) if start <= utc < end else timedelta(hours=-8)


def _utc(epoch: float) -> datetime:
    return datetime.fromtimestamp(epoch, timezone.utc).replace(tzinfo=None)


def pacific_date(epoch: float) -> str:
    utc = _utc(epoch)
    return (utc + pacific_offset(utc)).date().isoformat()


def next_daily_reset(epoch: float) -> float:
    """Epoch cua 0h (gio Pacific) ngay ke tiep: luc Google tinh lai han muc theo ngay."""
    utc = _utc(epoch)
    midnight = datetime.combine((utc + pacific_offset(utc)).date() + timedelta(days=1), time_of_day(0))
    for hour in (7, 8):
        u = midnight + timedelta(hours=hour)
        if u + pacific_offset(u) == midnight:
            return u.replace(tzinfo=timezone.utc).timestamp()
    return (midnight + timedelta(hours=8)).replace(tzinfo=timezone.utc).timestamp()


def format_local_time(epoch: float, now: float | None = None) -> str:
    """'14:00' neu cung ngay (gio may), khong thi '18/09 14:00'."""
    moment = datetime.fromtimestamp(epoch)
    today = datetime.fromtimestamp(now if now is not None else time.time()).date()
    return moment.strftime("%H:%M") if moment.date() == today else moment.strftime("%d/%m %H:%M")


def format_countdown(sec: float) -> str:
    sec = max(0, int(round(sec)))
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


# --------------------------------------------------------------------------
#  HAN MUC
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Quota:
    tpm: int = 0     # token dau vao moi phut
    rpm: int = 0     # yeu cau moi phut
    rpd: int = 0     # yeu cau moi ngay


def _new_model_entry() -> dict:
    return {
        "yeu_cau_hom_nay": 0, "token_hom_nay": 0, "yeu_cau_tong": 0, "token_tong": 0,
        "lan_dung_cuoi": None, "khoa_den": None, "khoa_vinh_vien": False, "ly_do_khoa": "",
        "chi_tiet_khoa": "", "luc_khoa": None, "loi_cuoi": "", "loai_loi_cuoi": "", "luc_loi_cuoi": None,
        "dem_loi": {}, "hoc_duoc": {}, "cac_lan_khoa_phut": [],
    }


def _normalize(data, date_str: str) -> dict:
    """Do du lieu doc tu file ve dung khuon: thieu truong nao thi them mac dinh."""
    if not isinstance(data, dict):
        data = {}
    data.setdefault("ngay", date_str)
    if not isinstance(data.get("model"), dict):
        data["model"] = {}
    if not isinstance(data.get("su_kien"), list):
        data["su_kien"] = []
    for name, m in list(data["model"].items()):
        if not isinstance(m, dict):
            data["model"][name] = _new_model_entry()
            continue
        for k, v in _new_model_entry().items():
            m.setdefault(k, v)
    return data


def read_usage_file(path: str, date_str: str) -> dict:
    """Doc su_dung.json; file khong co hay hong thi tra ve so trang."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return _normalize(json.load(f), date_str)
    except (OSError, ValueError):
        return _normalize(None, date_str)


def write_usage_file(path: str, data: dict) -> bool:
    """Ghi ra file .tmp roi os.replace, de khong bao gio co su_dung.json ghi dang do."""
    try:
        folder = os.path.dirname(path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = "%s.%d.tmp" % (path, os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return True
    except OSError as e:
        log.debug("Khong ghi duoc %s: %s", path, e)
        return False


class QuotaTracker:
    MAX_EVENTS = 300

    def __init__(self, path: str | None = None, clock=time.time):
        """duong_dan None = chi giu trong bo nho (test, hoac chay khong can luu)."""
        self.path = path
        self.clock = clock
        self._lock = threading.RLock()
        self._txn_lock = threading.Lock()       # xep hang cac luong CUA APP NAY truoc khoa file
        self._txn_owner: int | None = None      # luong dang o trong giao dich (de biet la long nhau)
        self.version = 0
        self._waiting: dict | None = None
        self._txn_depth = 0                     # dang o trong may lop giao dich
        self._dirty = False
        self._fingerprint: tuple | None = None  # (mtime, co) cua file luc doc lan cuoi
        self._data = self._load()

    # ------------------------------------------------------------ luu tru

    def _file_fingerprint(self) -> tuple:
        """(mtime, co) cua su_dung.json, (0, -1) neu chua co file. Re hon mo file ~700 lan."""
        try:
            st = os.stat(self.path)
        except OSError:
            return (0, -1)
        return (st.st_mtime_ns, st.st_size)

    def _load(self) -> dict:
        date_str = pacific_date(self.clock())
        if not self.path:
            return _normalize(None, date_str)
        # Lay van tay TRUOC khi doc: app kia ghi xen vao giua thi van tay con la cua
        # ban cu, lan sau doc lai. Doc thua mot lan khong sao, bo sot moi sai.
        self._fingerprint = self._file_fingerprint()
        return read_usage_file(self.path, date_str)

    def _reload(self, force: bool = False) -> bool:
        """
        Doc lai file (app kia co the vua ghi), tra ve True neu noi dung khac truoc.

        Duong DOC (giao dien hoi moi giay): so van tay truoc, giong thi khong mo file.
        Mot lan mo file ton ~7ms vi Windows Defender quet, ma moi trang lai hoi vai lan
        moi giay. Van tay co the trung du noi dung da doi, nen file vua ghi xong trong
        FINGERPRINT_GRACE_SEC giay thi van doc that -- tuc la luc app kia dang lam viec
        thi ben nay thay ngay, con luc ca hai deu ranh thi khong mo file lan nao.
        Duong GHI (_transaction) luon force: doc that duoi khoa file truoc khi sua,
        nen so dem cua hai app khong bao gio de len nhau.
        """
        if not self.path:
            return False
        if not force and self._fingerprint is not None:
            fingerprint = self._file_fingerprint()
            if fingerprint == self._fingerprint and time.time() - fingerprint[0] / 1e9 > FINGERPRINT_GRACE_SEC:
                return False
        old = self._data
        self._data = self._load()
        if self._data == old:
            return False
        self.version += 1
        return True

    def _save(self):
        if self.path and write_usage_file(self.path, self._data):
            self._fingerprint = self._file_fingerprint()   # vua ghi xong: khoi doc lai chinh minh

    @contextlib.contextmanager
    def _transaction(self):
        """
        Mot lan sua: gianh khoa file -> doc lai (app kia co the vua ghi) -> sua ->
        ghi -> nha khoa. Long nhau duoc: chi lop ngoai cung gianh khoa va ghi file.

        Thu tu gianh khoa LUON la _txn_lock -> khoa file -> _lock, va luc CHO
        khoa file (toi 5 giay neu app kia dang ghi) thi KHONG giu _lock: neu khong,
        luong giao dien goi revision() moi giay se dung hinh suot 5 giay do. Vi vay
        _sync() cung phai nha _lock truoc khi mo giao dich, khong thi khoa cheo.
        """
        if not self.path or self._txn_owner == threading.get_ident():
            # Long nhau (cung mot luong) hoac chi giu trong bo nho: khong dung khoa file.
            with self._lock:
                self._txn_depth += 1
                try:
                    yield
                finally:
                    self._txn_depth -= 1
            return
        with self._txn_lock:               # chan cac luong khac cua app nay
            with file_lock(self.path):     # chan app kia; luong doc van chay binh thuong
                with self._lock:
                    self._reload(force=True)
                    self._txn_depth = 1
                    self._txn_owner = threading.get_ident()
                    try:
                        yield
                    finally:
                        self._txn_owner = None
                        self._txn_depth = 0
                        if self._dirty:
                            self._dirty = False
                            self._save()

    def _needs_refresh(self) -> bool:
        """Co viec cho _refresh khong (hoi truoc de khoi mo giao dich vo ich)."""
        now = self.clock()
        if self._data.get("ngay") != pacific_date(now):
            return True
        return any(m.get("khoa_den") and not m.get("khoa_vinh_vien") and m["khoa_den"] <= now
                   for m in self._data["model"].values())

    def _sync(self):
        """
        Dau moi lan doc: app kia vua ghi thi doc lai; sang ngay moi hay het khoa thi
        cap nhat (viec cap nhat co ghi file nen phai mo mot giao dich).

        Mo giao dich SAU khi da nha _lock: thu tu gianh khoa phai la _txn_lock
        truoc, _lock sau (xem _transaction). Vi vay cac ham doc goi _sync() truoc roi
        moi "with self._lock", chu khong goi trong luc dang giu _lock.
        """
        with self._lock:
            self._reload()
            needs_refresh = self._needs_refresh()
        if needs_refresh:
            with self._transaction():
                self._refresh()

    def _changed(self):
        self.version += 1
        if self._txn_depth:
            self._dirty = True     # het giao dich moi ghi, luc do van con giu khoa file
        else:
            self._save()           # phong khi co cho sua ngoai giao dich

    def _model(self, name: str) -> dict:
        return self._data["model"].setdefault(name, _new_model_entry())

    def _add_event(self, model: str | None, kind: str, content: str, **extra):
        self._data["su_kien"].append({"luc": round(self.clock(), 1), "model": model or "", "loai": kind,
                                      "noi_dung": content, **extra})
        del self._data["su_kien"][:-self.MAX_EVENTS]

    def _refresh(self) -> bool:
        """Sang ngay moi thi dat lai bo dem; khoa het han thi mo. Tra ve True neu co thay doi."""
        now = self.clock()
        changed = False
        date_str = pacific_date(now)
        if self._data.get("ngay") != date_str:
            self._data["ngay"] = date_str
            for m in self._data["model"].values():
                m["yeu_cau_hom_nay"] = m["token_hom_nay"] = 0
            changed = True
        for name, m in self._data["model"].items():
            if m.get("khoa_den") and not m.get("khoa_vinh_vien") and m["khoa_den"] <= now:
                self._add_event(name, EVENT_LOCK_EXPIRED, m.get("ly_do_khoa") or "")
                self._clear_lock(m)
                changed = True
        if changed:
            self._changed()
        return changed

    @staticmethod
    def _clear_lock(m: dict):
        m.update(khoa_den=None, khoa_vinh_vien=False, ly_do_khoa="", chi_tiet_khoa="", luc_khoa=None)

    # ------------------------------------------------------------ ghi

    def record_request(self, model: str, token_count: int = 0):
        with self._transaction():
            self._refresh()
            m = self._model(model)
            m["yeu_cau_hom_nay"] += 1
            m["yeu_cau_tong"] += 1
            m["token_hom_nay"] += max(0, int(token_count or 0))
            m["token_tong"] += max(0, int(token_count or 0))
            m["lan_dung_cuoi"] = round(self.clock(), 1)
            self._changed()

    def record_error(self, model: str, kind: str, message: str):
        with self._transaction():
            m = self._model(model)
            m["dem_loi"][kind] = int(m["dem_loi"].get(kind, 0)) + 1
            m.update(loi_cuoi=str(message)[:500], loai_loi_cuoi=kind, luc_loi_cuoi=round(self.clock(), 1))
            self._add_event(model, EVENT_ERROR, str(message)[:300], loai_loi=kind)
            self._changed()

    def learn_quota(self, model: str, field_name: str, value: int):
        """Nho han muc Google bao trong loi 429 (vd rpd = 25)."""
        if field_name not in QUOTA_FIELDS or not value or value <= 0:
            return
        with self._transaction():
            m = self._model(model)
            if m["hoc_duoc"].get(field_name) == int(value):
                return
            m["hoc_duoc"][field_name] = int(value)
            self._add_event(model, EVENT_LEARN_LIMIT, f"{field_name} = {int(value)}")
            log.info("   Google bao han muc cua %s: %s = %d. Da ghi nho.", model, field_name, int(value))
            self._changed()

    def forget_quota(self, model: str | None = None):
        with self._transaction():
            for name, m in self._data["model"].items():
                if model is None or name == model:
                    m["hoc_duoc"] = {}
            self._changed()

    def lock(self, model: str, until: float | None, reason: str, details: str = ""):
        """den None = khoa cho toi khi bam Mo khoa (vd model khong ton tai)."""
        with self._transaction():
            now = self.clock()
            m = self._model(model)
            if until is not None and m.get("khoa_den") and not m.get("khoa_vinh_vien") and m["khoa_den"] > until \
                    and m.get("ly_do_khoa") in (LOCK_DAILY_QUOTA, LOCK_REACHED_DAILY):
                return  # dang khoa theo ngay thi khong rut ngan
            m.update(khoa_den=round(until, 1) if until is not None else None, khoa_vinh_vien=until is None,
                     ly_do_khoa=reason, chi_tiet_khoa=str(details)[:500], luc_khoa=round(now, 1))
            if reason == LOCK_MINUTE_QUOTA:
                m["cac_lan_khoa_phut"] = [t for t in m["cac_lan_khoa_phut"] if now - t < 3600] + [round(now, 1)]
            until_txt = format_local_time(until, now) if until is not None else "khi mo tay"
            self._add_event(model, EVENT_LOCK, str(details)[:300], ly_do=reason, den=m["khoa_den"])
            log.warning("   Khoa model %s toi %s (%s).", model, until_txt, reason)
            self._changed()

    def unlock(self, model: str):
        with self._transaction():
            m = self._model(model)
            if not m.get("khoa_den") and not m.get("khoa_vinh_vien"):
                return
            self._clear_lock(m)
            m["cac_lan_khoa_phut"] = []
            self._add_event(model, EVENT_UNLOCK, "")
            log.info("Da mo khoa model %s.", model)
            self._changed()

    def record_model_switch(self, from_model: str, to_model: str, reason: str):
        with self._transaction():
            self._add_event(to_model, EVENT_SWITCH_MODEL, reason, tu_model=from_model)
            self._changed()

    def set_waiting(self, model: str | None, reason: str, until: float, details: str = ""):
        with self._lock:
            self._waiting = {"model": model or "", "ly_do": reason, "den": until, "chi_tiet": details,
                             "tu": self.clock()}
            self.version += 1

    def clear_waiting(self):
        with self._lock:
            if self._waiting is not None:
                self._waiting = None
                self.version += 1

    def reset_counters(self, model: str | None = None):
        with self._transaction():
            for name, m in self._data["model"].items():
                if model is None or name == model:
                    m["yeu_cau_hom_nay"] = m["token_hom_nay"] = 0
            self._changed()

    def clear_history(self):
        with self._transaction():
            self._data["su_kien"] = []
            self._changed()

    # ------------------------------------------------------------ doc
    # Moi ham doc: _sync() TRUOC, roi moi "with self._lock" (xem _sync).

    @staticmethod
    def _is_locked(m: dict | None) -> bool:
        return bool(m and (m.get("khoa_den") or m.get("khoa_vinh_vien")))

    def lock_status(self, model: str) -> tuple[bool, float | None, str, str]:
        """(dang khoa, khoa den (None = den khi mo tay), ly do, chi tiet)."""
        self._sync()
        with self._lock:
            m = self._data["model"].get(model)
            if not self._is_locked(m):
                return False, None, "", ""
            return True, m.get("khoa_den"), m.get("ly_do_khoa") or "", m.get("chi_tiet_khoa") or ""

    def is_locked(self, model: str) -> bool:
        return self.lock_status(model)[0]

    def requests_today(self, model: str) -> int:
        self._sync()
        with self._lock:
            m = self._data["model"].get(model)
            return int(m["yeu_cau_hom_nay"]) if m else 0

    def recent_minute_locks(self, model: str, within_seconds: float = 900) -> int:
        self._sync()
        with self._lock:
            m = self._data["model"].get(model)
            now = self.clock()
            return sum(1 for t in (m or {}).get("cac_lan_khoa_phut", []) if now - t < within_seconds)

    def learned_limits(self, model: str) -> dict:
        self._sync()
        with self._lock:
            m = self._data["model"].get(model)
            return dict(m["hoc_duoc"]) if m else {}

    def limit(self, cfg, model: str) -> Quota:
        """
        Han muc dung de gian nhip / khoa truoc: so khai bao trong [HAN_MUC] (> 0), khong thi so
        Google da bao, khong nua thi model chua khai bao dung gioi_han_token_moi_phut cho token/phut.
        """
        declared = cfg.model_quotas.get(model)
        learned = self.learned_limits(model)
        value = []
        for i, field_name in enumerate(QUOTA_FIELDS):
            num = int(declared[i]) if declared else 0
            if num <= 0:
                num = int(learned.get(field_name) or 0)
            if num <= 0 and not declared and field_name == "tpm":
                num = int(cfg.token_rate_limit or 0)
            value.append(max(0, num))
        return Quota(*value)

    def models(self) -> list[str]:
        self._sync()
        with self._lock:
            return list(self._data["model"])

    def snapshot(self) -> dict:
        """Ban sao de giao dien ve: {'ngay', 'model': {...}, 'su_kien': [...], 'dang_cho': {...} | None}."""
        self._sync()
        with self._lock:
            result = copy.deepcopy(self._data)
            result["dang_cho"] = copy.deepcopy(self._waiting)
            return result

    def revision(self) -> tuple:
        """Doi khi co gi can ve lai (ke ca khi khoa tu het han)."""
        self._sync()
        with self._lock:
            # Doc thang trong _data, khong goi is_locked() tung model: moi lan goi la
            # mot lan _sync() nua, ma ham nay chay moi giay.
            return self.version, tuple(sorted(t for t, m in self._data["model"].items()
                                              if self._is_locked(m)))


# --------------------------------------------------------------------------
#  GOP FILE CU VAO FILE CHUNG (mot lan, luc app khoi dong)
# --------------------------------------------------------------------------

def _newer(x, y):
    """Cai nao xay ra sau thi thang (None = chua tung)."""
    return max(x or 0, y or 0) or None


def merge_usage(a: dict, b: dict) -> dict:
    """
    Gop hai so theo doi lam mot: cong don so dem, giu khoa moi nhat, tron lich su.
    Dung khi chuyen su_dung.json cu cua tung app vao file dung chung.
    """
    date_a, date_b = a.get("ngay") or "", b.get("ngay") or ""
    date_str = max(date_a, date_b)          # "YYYY-MM-DD" so sanh chuoi la dung thu tu
    result = {"ngay": date_str, "model": {}, "su_kien": []}
    for name in sorted(set(a["model"]) | set(b["model"])):
        entry_a = a["model"].get(name) or _new_model_entry()
        entry_b = b["model"].get(name) or _new_model_entry()
        m = _new_model_entry()
        m["yeu_cau_tong"] = int(entry_a["yeu_cau_tong"]) + int(entry_b["yeu_cau_tong"])
        m["token_tong"] = int(entry_a["token_tong"]) + int(entry_b["token_tong"])
        # So trong ngay chi cong khi ben do van con dung ngay hom nay; ben cu hon
        # coi nhu da qua luc Google dat lai han muc.
        for field_name in ("yeu_cau_hom_nay", "token_hom_nay"):
            m[field_name] = (int(entry_a[field_name]) if date_a == date_str else 0) + \
                        (int(entry_b[field_name]) if date_b == date_str else 0)
        m["lan_dung_cuoi"] = _newer(entry_a["lan_dung_cuoi"], entry_b["lan_dung_cuoi"])
        # Khoa: ben nao dang khoa thi giu khoa do (ca hai cung khoa thi lay lan khoa
        # sau). Giu nham mot khoa chi mat cong bam Mo khoa, bo nham thi dot han muc.
        newer = entry_a if (entry_a["luc_khoa"] or 0) >= (entry_b["luc_khoa"] or 0) else entry_b
        for field_name in ("khoa_den", "khoa_vinh_vien", "ly_do_khoa", "chi_tiet_khoa", "luc_khoa"):
            m[field_name] = newer[field_name]
        newest_error = entry_a if (entry_a["luc_loi_cuoi"] or 0) >= (entry_b["luc_loi_cuoi"] or 0) else entry_b
        for field_name in ("loi_cuoi", "loai_loi_cuoi", "luc_loi_cuoi"):
            m[field_name] = newest_error[field_name]
        m["dem_loi"] = {k: int(entry_a["dem_loi"].get(k, 0)) + int(entry_b["dem_loi"].get(k, 0))
                        for k in sorted(set(entry_a["dem_loi"]) | set(entry_b["dem_loi"]))}
        m["hoc_duoc"] = {**entry_a["hoc_duoc"], **entry_b["hoc_duoc"]}
        m["cac_lan_khoa_phut"] = sorted(set(entry_a["cac_lan_khoa_phut"]) | set(entry_b["cac_lan_khoa_phut"]))[-50:]
        result["model"][name] = m
    events = sorted(a["su_kien"] + b["su_kien"], key=lambda event: event.get("luc") or 0)
    result["su_kien"] = events[-QuotaTracker.MAX_EVENTS:]
    return result


def merge_legacy_usage_files(shared_file: str | None = None, clock=time.time) -> list[str]:
    """
    Gop su_dung.json cu (moi app mot noi, hoi chua co thu muc dung chung) vao file
    chung, roi doi ten file cu thanh su_dung.json.da_gop de lan sau khong gop lai.
    Tra ve danh sach file cu da gop.
    """
    from common_paths import USAGE_FILE, legacy_usage_files
    shared_file = shared_file or USAGE_FILE
    legacy = [p for p in legacy_usage_files()
              if os.path.normcase(p) != os.path.normcase(shared_file)]
    if not legacy:
        return []
    date_str = pacific_date(clock())
    merged_files = []
    with file_lock(shared_file):
        shared = read_usage_file(shared_file, date_str)
        for p in legacy:
            shared = merge_usage(shared, read_usage_file(p, date_str))
            merged_files.append(p)
        if not write_usage_file(shared_file, shared):
            return []
        for p in merged_files:
            try:
                os.replace(p, p + MERGED_SUFFIX)
            except OSError as e:
                log.debug("Khong doi ten duoc %s: %s", p, e)
    log.info("Da gop %d file su_dung.json cu vao %s.", len(merged_files), shared_file)
    return merged_files


_SHARED_TRACKER: QuotaTracker | None = None
_CREATE_LOCK = threading.Lock()


def tracker() -> QuotaTracker:
    """So dung chung cua Guzz, GoogleAITranscribe va Header, trong thu muc dung chung."""
    global _SHARED_TRACKER
    with _CREATE_LOCK:
        if _SHARED_TRACKER is None:
            from common_paths import USAGE_FILE
            merge_legacy_usage_files(USAGE_FILE)
            _SHARED_TRACKER = QuotaTracker(USAGE_FILE)
        return _SHARED_TRACKER
