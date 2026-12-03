"""
Cac tham chieu trong GUI la CHUOI nen doi ten khong lam no bao loi: doc thang ma nguon
de bat cho lech. Khong import PySide6 o day, chi doc file.
"""
import ast
import glob
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGES_DIR = os.path.join(APP_DIR, "gui", "pages")


def _source(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


class TestPageNames(unittest.TestCase):
    """Nut "sang trang khac" phat ten trang dang chuoi; main.py tra ten do ra trang."""

    def setUp(self):
        self.page_names = {}
        for path in glob.glob(os.path.join(PAGES_DIR, "*.py")):
            m = re.search(r'^PAGE_NAME = "([^"]+)"', _source(path), re.M)
            if m:
                self.page_names[os.path.basename(path)] = m.group(1)

        self.registry = self._registry()

    @staticmethod
    def _registry() -> set:
        """Khoa cua self._pages_by_name trong gui/main.py - cho nay moi la cho tra ten ra trang."""
        tree = ast.parse(_source(os.path.join(APP_DIR, "gui", "main.py")))
        for node in ast.walk(tree):
            if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)
                    and any(getattr(t, "attr", "") == "_pages_by_name" for t in node.targets)):
                return {k.value for k in node.value.keys}
        return set()

    def test_registry_knows_every_page_that_has_a_name(self):
        self.assertTrue(self.registry)
        # Trang Chuyen doi la trang dau, khong ai xin mo no nen khong can trong so.
        missing = (set(self.page_names.values()) - {"transcribe"}) - self.registry
        self.assertEqual(missing, set(), f"PAGE_NAME khong co trong _pages_by_name: {missing}")

    def test_emitted_page_names_exist(self):
        emitted = []
        for path in glob.glob(os.path.join(PAGES_DIR, "*.py")):
            for name in re.findall(r'open_page_requested\.emit\("([^"]+)"\)', _source(path)):
                emitted.append((os.path.basename(path), name))
        self.assertTrue(emitted)
        unknown = [e for e in emitted if e[1] not in self.registry]
        self.assertEqual(unknown, [], f"ten trang khong co that: {unknown}")


class TestDataKeysStayVietnamese(unittest.TestCase):
    """Khoa nam trong su_dung.json (dung chung voi GoogleAITranscribe) khong duoc doi sang tieng Anh."""

    def test_error_kinds_of_the_quota_page_are_the_real_ones(self):
        import google_ai
        import quota
        src = _source(os.path.join(PAGES_DIR, "quota.py"))
        names = re.search(r"_ERROR_KINDS = \[(.*?)\]", src, re.S).group(1)
        kinds = [n.strip().split(".")[-1] for n in names.split(",")]
        values = [getattr(google_ai, k, None) or getattr(quota, k, None) for k in kinds]
        self.assertIn(google_ai.ERR_QUOTA, values)          # "han_muc", khong phai "quota"
        self.assertIn(quota.LOCK_DAILY_QUOTA, values)
        self.assertEqual(sorted(values), sorted({
            google_ai.ERR_OVERLOAD, google_ai.ERR_QUOTA, google_ai.ERR_BLOCKED, google_ai.ERR_MODEL,
            google_ai.ERR_CONFIG, google_ai.ERR_TEMPORARY, google_ai.ERR_OTHER, quota.LOCK_DAILY_QUOTA,
        }))

    def test_every_error_kind_has_a_translation(self):
        table = _source(os.path.join(APP_DIR, "gui", "i18n.py"))
        import google_ai
        import quota
        for kind in (google_ai.ERR_OVERLOAD, google_ai.ERR_QUOTA, google_ai.ERR_BLOCKED, google_ai.ERR_MODEL,
                     google_ai.ERR_CONFIG, google_ai.ERR_TEMPORARY, google_ai.ERR_OTHER, quota.LOCK_DAILY_QUOTA):
            self.assertIn(f'"use_err_{kind}"', table)


class TestFilesTheGuiOpens(unittest.TestCase):
    """Nut "khoi phuc mac dinh" mo tep mau trong thu muc app: tep do phai con that."""

    def test_prompt_files_opened_by_the_pages_exist(self):
        import config
        wanted = {"google_ai.py": "prompt.txt", "speaker.py": config.DEFAULT_DIARIZATION_PROMPT}
        for page, expected in wanted.items():
            src = _source(os.path.join(PAGES_DIR, page))
            m = re.search(r'os\.path\.join\(APP_DIR, ([^)]+)\)', src)
            self.assertIsNotNone(m, page)
            self.assertTrue(os.path.isfile(os.path.join(APP_DIR, expected)), expected)
        # Ten tep cung (neu co) phai la tep dang ton tai, khong phai ten cu.
        for path in glob.glob(os.path.join(PAGES_DIR, "*.py")):
            for name in re.findall(r'os\.path\.join\(APP_DIR, "([^"]+\.txt)"\)', _source(path)):
                self.assertTrue(os.path.isfile(os.path.join(APP_DIR, name)),
                                f"{os.path.basename(path)} mo {name} nhung tep do khong con")


if __name__ == "__main__":
    unittest.main()
