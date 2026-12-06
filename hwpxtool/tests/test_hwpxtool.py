#!/usr/bin/env python3
"""hwpxtool 시험 — 가짜 최소 hwpx(시험 안에서 만듦)만 쓴다. 실제 서식·문서는 쓰지 않는다.
  python3 -B tests/test_hwpxtool.py      # 끝에 OK
본다: 채우기(바꾼 개수·못 찾으면 저장 안 함·원본 그대로) · 바꾼 문단만 줄 배치 기록을 뺌(바깥 문단·바꾸지 않은 문단·안쪽 다른 칸은 그대로, --keep-lineseg) ·
      결과 이름 NFC · 점검(구조 0·1, 내부 표시 2, --no-markers, --marker) · 읽기.
조합용 자모는 코드 꼴로 만든다(편집기가 NFC로 저장해도 시험 뜻이 바뀌지 않게).
"""
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
import unittest
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(HERE), "hwpxtool.py")
sys.path.insert(0, os.path.dirname(HERE))
import hwpxtool as H  # noqa: E402

NS = 'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph" xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section"'
LSEG = '<hp:linesegarray><hp:lineseg textpos="0" vertpos="0" vertsize="1000" textheight="1000" baseline="850" spacing="600" horzpos="0" horzsize="42520" flags="393216"/></hp:linesegarray>'


def para(text, pid, lseg=True, inner=""):
    return (f'<hp:p id="{pid}" paraPrIDRef="0" styleIDRef="0"><hp:run charPrIDRef="0">{inner}<hp:t>{text}</hp:t></hp:run>'
            + (LSEG if lseg else "") + "</hp:p>")


def table(cells):
    tcs = "".join(f'<hp:tc><hp:subList>{p}</hp:subList><hp:cellAddr colAddr="{i}" rowAddr="0"/><hp:cellSpan colSpan="1" rowSpan="1"/></hp:tc>'
                  for i, p in enumerate(cells))
    return f'<hp:tbl rowCnt="1" colCnt="{len(cells)}"><hp:tr>{tcs}</hp:tr></hp:tbl>'


def section():
    # 1: 바꿀 문단 · 2: 안 바꿀 문단 · 3: 표를 품은 바깥 문단(자기 글자 「바깥」 + 칸 둘 — 왼쪽 칸만 바꿈) · 4: 빈 문단
    outer = ('<hp:p id="3" paraPrIDRef="0" styleIDRef="0"><hp:run charPrIDRef="0">'
             + table([para("{{칸}}", 31), para("그대로 칸", 32)]) + '<hp:t>바깥</hp:t></hp:run>' + LSEG + '</hp:p>')
    return (f'<?xml version="1.0" encoding="UTF-8"?><hs:sec {NS}>' + para("{{기관명}} 귀하", 1) + para("바꾸지 않는 문단", 2)
            + outer + '<hp:p id="4" paraPrIDRef="0" styleIDRef="0"/></hs:sec>')


def make(path, sec=None):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), b"application/hwp+zip")   # 맨 앞·무압축
        for n, b in [("version.xml", '<?xml version="1.0"?><v/>'), ("Contents/header.xml", '<?xml version="1.0"?><h/>'),
                     ("Contents/content.hpf", '<?xml version="1.0"?><c/>'), ("META-INF/container.xml", '<?xml version="1.0"?><m/>'),
                     ("Contents/section0.xml", sec or section()), ("Preview/PrvText.txt", "옛 미리보기")]:
            zi = zipfile.ZipInfo(n)
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, b if isinstance(b, bytes) else b.encode("utf-8"))


def rb(path):
    with open(path, "rb") as f:
        return f.read()


def sec_of(path):
    with zipfile.ZipFile(path) as z:
        return z.read("Contents/section0.xml").decode("utf-8")


def lseg_of(xml, pid):
    """id=pid 문단 자신의 줄 배치 기록 수(안쪽 문단 것은 빼고)."""
    spans = H.para_spans(xml)
    ps = [sp for sp in spans if xml.startswith(f'<hp:p id="{pid}"', sp[0])][0]
    inner = [sp for sp in spans if ps[0] < sp[0] and sp[1] <= ps[1]]
    return sum(1 for m in H.LSEG_RE.finditer(xml, ps[0], ps[1]) if not any(a <= m.start() < b for a, b in inner))


def cli(*args):
    r = subprocess.run([sys.executable, "-B", TOOL] + list(args), capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="hwpxt_")
        self.src = os.path.join(self.d, "form.hwtx")
        make(self.src)
        self.orig = rb(self.src)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.d, ignore_errors=True)

    def test_fill_drops_lineseg_only_in_changed_paragraphs(self):
        dst = os.path.join(self.d, "out.hwpx")
        st = {}
        hits = H.fill(self.src, dst, [("{{기관명}}", "가나 기관"), ("{{칸}}", "채운 칸")], stats=st)
        self.assertEqual(hits, {"{{기관명}}": 1, "{{칸}}": 1})
        x = sec_of(dst)
        self.assertIn("가나 기관 귀하", x)
        self.assertEqual((lseg_of(x, 1), lseg_of(x, 2), lseg_of(x, 3), lseg_of(x, 31), lseg_of(x, 32)), (0, 1, 1, 0, 1))
        self.assertEqual(st["lineseg"], 2)
        self.assertEqual(H.check(dst), [])
        self.assertEqual(rb(self.src), self.orig)        # 원본 그대로

    def test_outer_own_text_change_keeps_inner_cells(self):
        dst = os.path.join(self.d, "out2.hwpx")
        H.fill(self.src, dst, [("바깥", "바깥 고침")])
        x = sec_of(dst)
        self.assertEqual((lseg_of(x, 3), lseg_of(x, 31), lseg_of(x, 32), lseg_of(x, 1)), (0, 1, 1, 1))

    def test_keep_lineseg(self):
        dst = os.path.join(self.d, "keep.hwpx")
        st = {}
        H.fill(self.src, dst, [("{{기관명}}", "가")], keep_lineseg=True, stats=st)
        x = sec_of(dst)
        self.assertEqual(x.count("<hp:linesegarray>"), sec_of(self.src).count("<hp:linesegarray>"))
        self.assertEqual(st["lineseg"], 0)

    def test_same_text_replacement_counts_but_keeps_lineseg(self):
        dst = os.path.join(self.d, "same.hwpx")
        H.fill(self.src, dst, [("귀하", "귀하")])                        # 글자가 그대로면 문단도 그대로
        self.assertEqual(lseg_of(sec_of(dst), 1), 1)

    def test_missing_text_saves_nothing(self):
        dst = os.path.join(self.d, "none.hwpx")
        with self.assertRaises(SystemExit):
            H.fill(self.src, dst, [("{{기관명}}", "가"), ("없는 글자", "나")])
        self.assertFalse(os.path.exists(dst))

    def test_result_name_nfc(self):
        nfd = os.path.join(self.d, unicodedata.normalize("NFD", "결과_한글.hwpx"))
        st = {}
        H.fill(self.src, nfd, [("{{기관명}}", "가")], stats=st)
        names = os.listdir(self.d)
        made = [n for n in names if unicodedata.normalize("NFC", n) == "결과_한글.hwpx"]
        self.assertEqual(len(made), 1)
        self.assertTrue(unicodedata.is_normalized("NFC", made[0]))     # 디스크에 NFC로 만들어짐
        self.assertEqual(st["dst"], os.path.join(self.d, "결과_한글.hwpx"))

    def test_cli_fill_prints_counts(self):
        dst = os.path.join(self.d, "cli.hwpx")
        rc, out = cli("fill", self.src, dst, "{{기관명}}=>가", "{{칸}}=>나")
        self.assertEqual(rc, 0, out)
        self.assertIn("줄 배치 기록 뺀 문단: 2", out)
        rc, out = cli("fill", self.src, os.path.join(self.d, "cli2.hwpx"), "{{기관명}}=>가", "--keep-lineseg")
        self.assertIn("줄 배치 기록 뺀 문단: 0 (--keep-lineseg)", out)

    def test_check_markers_and_codes(self):
        rc, out = cli("check", self.src)                     # 채우지 않은 서식: {{기관명}}·{{칸}}
        self.assertEqual(rc, 2, out)
        self.assertIn("{{기관명}}", out)
        rc, out = cli("check", self.src, "--no-markers")
        self.assertEqual((rc, out.strip()), (0, "이상 없음"))
        dst = os.path.join(self.d, "ok.hwpx")
        H.fill(self.src, dst, [("{{기관명}}", "가"), ("{{칸}}", "나")])
        rc, out = cli("check", dst)
        self.assertEqual((rc, out.strip()), (0, "이상 없음"))
        rc, out = cli("check", dst, "--marker", "바깥")
        self.assertEqual(rc, 2, out)
        self.assertIn("「바깥」", out)
        sec = section().replace("바꾸지 않는 문단", "금액은 확인 필요")
        p = os.path.join(self.d, "m.hwpx")
        make(p, sec)
        rc, out = cli("check", p, "--no-markers")
        self.assertEqual(rc, 0)
        rc, out = cli("check", p)
        self.assertEqual(rc, 2)
        self.assertIn("확인 필요", out)

    def test_check_structure_problem_is_1(self):
        p = os.path.join(self.d, "bad.hwpx")
        make(p, section().replace("</hs:sec>", ""))           # XML 깨짐
        rc, out = cli("check", p)
        self.assertEqual(rc, 1, out)
        self.assertIn("XML 오류", out)

    def test_read_still_works(self):
        dst = os.path.join(self.d, "r.hwpx")
        H.fill(self.src, dst, [("{{기관명}}", "가")])
        md = H.read(dst)
        self.assertIn("가 귀하", md)
        self.assertIn("그대로 칸", md)

    def test_para_spans_nested(self):
        x = sec_of(self.src)
        spans = H.para_spans(x)
        self.assertEqual(len(spans), 6)                       # 1·2·3·31·32·빈 문단 4
        self.assertEqual(len(re.findall(r"<hp:p ", x)), 6)


if __name__ == "__main__":
    unittest.main(verbosity=1)
