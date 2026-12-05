#!/usr/bin/env python3
"""hwpxtool 문단 지우기·복제 시험(paras·del·dup·edit) — 가짜 최소 hwpx(시험 안에서 만듦)만 쓴다.
  python3 -B tests/test_paras.py      # 끝에 OK
본다: 번호·자리 · 지우기(번호·글자·--all) · 복제(뒤·앞·바꿔 넣기·여러 개·글자 넣기·묶음) · 줄 배치 기록 빼는 범위(같은 그릇 뒤 + 위로) ·
      사본 개체 id·zOrder 새 번호·필드 짝 · 쪽 나눔 · 거부 조건(저장 안 함) · 원본 번호 기준 여러 작업 · 바이트 보존 · NFC · 미리보기 · 명령줄.
"""
import json
import os
import re
import shutil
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
LSEG = '<hp:linesegarray><hp:lineseg textpos="0" vertpos="{v}" vertsize="1000" textheight="1000" baseline="850" spacing="600" horzpos="0" horzsize="42520" flags="393216"/></hp:linesegarray>'


def P(text, v, pb="0", inner="", lseg=True, run='<hp:run charPrIDRef="0">'):
    body = inner + (f"<hp:t>{text}</hp:t>" if text is not None else "")
    r = run + body + "</hp:run>" if not run.endswith("/>") else run
    return (f'<hp:p id="2147483648" paraPrIDRef="0" styleIDRef="0" pageBreak="{pb}" columnBreak="0" merged="0">{r}'
            + (LSEG.format(v=v) if lseg else "") + "</hp:p>")


def TBL(cells, tid="1000", z="0"):
    tcs = "".join(f'<hp:tc><hp:subList id="" vertAlign="CENTER">{"".join(ps)}</hp:subList><hp:cellAddr colAddr="{i}" rowAddr="0"/>'
                  f'<hp:cellSpan colSpan="1" rowSpan="1"/></hp:tc>' for i, ps in enumerate(cells))
    return f'<hp:tbl id="{tid}" zOrder="{z}" rowCnt="1" colCnt="{len(cells)}"><hp:tr>{tcs}</hp:tr></hp:tbl>'


SECP = ('<hp:p id="0" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0">'
        '<hp:secPr id="" textDirection="HORIZONTAL"/><hp:ctrl><hp:colPr id="" type="NEWSPAPER" colCount="1"/></hp:ctrl></hp:run>'
        '<hp:run charPrIDRef="0"><hp:t>제목</hp:t></hp:run>' + LSEG.format(v=0) + '</hp:p>')
FIELD = ('<hp:fieldBegin id="500" type="HYPERLINK" name="" editable="0" dirty="0" zorder="-1" fieldid="627272811"/>'
         '<hp:t>필드 글자</hp:t><hp:fieldEnd beginIDRef="500" fieldid="627272811"/>')


def section():
    # 0 구역 설정 · 1 첫째 · 2 둘째 · 3 표 문단(바깥) [칸1: 4 칸 하나 · 5 칸 둘 · 6 빈 run] [칸2: 7 옆 칸] · 8 필드 · 9 쪽 나눔 · 10 끝
    outer = ('<hp:p id="0" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0">'
             + TBL([[P("칸 하나", 0), P("칸 둘", 1000), P(None, 2000, run='<hp:run charPrIDRef="10"/>')], [P("옆 칸", 0)]])
             + "<hp:t>바깥</hp:t></hp:run>" + LSEG.format(v=3000) + "</hp:p>")
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?><hs:sec {NS}>' + SECP + P("첫째 문단", 1000)
            + P("둘째 문단 지울 것", 2000) + outer + P(None, 9000, inner=FIELD) + P("새 쪽", 0, pb="1") + P("끝 문단", 1000) + "</hs:sec>")


def make(path, sec=None, sec1=None):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype"), b"application/hwp+zip")
        items = [("version.xml", '<?xml version="1.0"?><v/>'), ("Contents/header.xml", '<?xml version="1.0"?><h/>'),
                 ("Contents/content.hpf", '<?xml version="1.0"?><c/>'), ("META-INF/container.xml", '<?xml version="1.0"?><m/>'),
                 ("Contents/section0.xml", sec or section())]
        items += [("Contents/section1.xml", sec1)] if sec1 else []
        items += [("Preview/PrvText.txt", "옛 미리보기")]
        for n, b in items:
            zi = zipfile.ZipInfo(n)
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, b if isinstance(b, bytes) else b.encode("utf-8"))


def sec_bytes(path, n=0):
    with zipfile.ZipFile(path) as z:
        return z.read("Contents/section%d.xml" % n)


def E():
    return H._paras_engine()


def parsed(path):
    return E().Section(sec_bytes(path))


def own_lseg(path):
    """[(자기 글자, 자기 줄 배치 기록 수)] 문서 순서."""
    s = parsed(path)
    return [(p.own_text(), len(p.own_lseg)) for p in s.paras]


def cli(*args):
    r = subprocess.run([sys.executable, "-B", TOOL] + list(args), capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="hwpxp_")
        self.src = os.path.join(self.d, "form.hwpx")
        make(self.src)
        with open(self.src, "rb") as f:
            self.orig = f.read()
        self.dst = os.path.join(self.d, "out.hwpx")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def unchanged(self):
        with open(self.src, "rb") as f:
            self.assertEqual(f.read(), self.orig)

    def refused(self, specs, msg):
        with self.assertRaises(SystemExit) as cm:
            H.edit(self.src, self.dst, specs)
        self.assertIn(msg, str(cm.exception))
        self.assertFalse(os.path.exists(self.dst))
        self.unchanged()

    # ------------------------------------------------------------ 목록
    def test_paras_numbering_and_where(self):
        rows = H.paras(self.src)
        self.assertEqual([r["no"] for r in rows], list(range(11)))
        self.assertEqual(rows[0]["marks"], ["구역 설정"])
        self.assertEqual((rows[3]["where"], rows[3]["text"], rows[3]["marks"]), ("본문", "바깥", ["표 1"]))
        self.assertEqual([rows[k]["where"] for k in (4, 5, 6, 7)], ["표1 1행1열"] * 3 + ["표1 1행2열"])
        self.assertEqual((rows[6]["text"], rows[8]["text"], rows[9]["marks"]), ("", "필드 글자", ["쪽 나눔"]))
        txt = H.format_paras(rows, top=True)
        self.assertNotIn("칸 하나", txt)
        self.assertIn("(빈 문단)", H.format_paras(rows))

    # ------------------------------------------------------------ 지우기
    def test_del_top_level_lineseg_and_bytes(self):
        rep = H.edit(self.src, self.dst, [{"op": "del", "at": 2}])
        self.assertEqual(rep["paras"][0], (11, 10))
        got = own_lseg(self.dst)
        self.assertNotIn("둘째 문단 지울 것", [t for t, _ in got])
        d = dict(got)
        self.assertEqual((d["제목"], d["첫째 문단"]), (1, 1))                       # 앞 문단은 그대로
        self.assertEqual((d["바깥"], d["필드 글자"], d["새 쪽"], d["끝 문단"]), (0, 0, 0, 0))   # 뒤 본문 문단은 뺌
        self.assertEqual((d["칸 하나"], d["칸 둘"], d["옆 칸"]), (1, 1, 1))           # 칸 안은 그대로
        self.assertEqual(rep["lineseg"], 4)
        src_sec, new_sec = sec_bytes(self.src), sec_bytes(self.dst)
        cut = parsed(self.src).paras[2].start
        self.assertEqual(new_sec[:cut], src_sec[:cut])                              # 앞부분 바이트 그대로
        self.assertEqual(H.check(self.dst), [])
        self.unchanged()

    def test_del_find_unique_all_and_ambiguous(self):
        self.refused([{"op": "del", "find": "문단"}], "--all")
        self.refused([{"op": "del", "find": "없는 글자"}], "없음")
        self.refused([{"op": "del", "find": ""}], "비어")
        rep = H.edit(self.src, os.path.join(self.d, "a.hwpx"), [{"op": "del", "find": "지울 것"}])
        self.assertEqual([n for n, _ in rep["deleted"]], [2])
        rep = H.edit(self.src, os.path.join(self.d, "b.hwpx"), [{"op": "del", "find": ["첫째", "끝 문단"]}])
        self.assertEqual([n for n, _ in rep["deleted"]], [1, 10])
        rep = H.edit(self.src, os.path.join(self.d, "c.hwpx"), [{"op": "del", "find": "칸 ", "all": True}])
        self.assertEqual([n for n, _ in rep["deleted"]], [4, 5])                    # 「칸 」 든 문단 둘 — 칸1의 빈 문단 6은 남음
        self.refused([{"op": "del", "find": "칸", "all": True}], "하나는 남아야")       # 「옆 칸」까지 지우면 칸2가 빔

    def test_del_in_cell_propagates_up(self):
        H.edit(self.src, self.dst, [{"op": "del", "at": 5}])
        d = dict(own_lseg(self.dst))
        self.assertEqual((d["칸 하나"], d["옆 칸"], d["첫째 문단"], d["둘째 문단 지울 것"]), (1, 1, 1, 1))
        self.assertEqual((d[""], d["바깥"], d["필드 글자"], d["끝 문단"]), (0, 0, 0, 0))  # 칸 안 뒤 문단 · 표 문단 · 그 뒤
        self.assertEqual(len(parsed(self.dst).paras), 10)

    def test_keep_lineseg(self):
        rep = H.edit(self.src, self.dst, [{"op": "del", "at": 2}], keep_lineseg=True)
        self.assertEqual(rep["lineseg"], 0)
        self.assertTrue(all(n == 1 for _, n in own_lseg(self.dst)))

    # ------------------------------------------------------------ 복제
    def test_dup_after_times(self):
        rep = H.edit(self.src, self.dst, [{"op": "dup", "at": 1, "times": 2}])
        got = own_lseg(self.dst)
        self.assertEqual(got[1:4], [("첫째 문단", 1), ("첫째 문단", 0), ("첫째 문단", 0)])   # 원래 그대로 · 사본은 기록 없음
        self.assertEqual(dict(got)["둘째 문단 지울 것"], 0)
        self.assertEqual(rep["paras"][0], (11, 13))
        self.assertEqual(H.check(self.dst), [])

    def test_dup_text_replace_into_empty_run_and_escape(self):
        H.edit(self.src, self.dst, [{"op": "dup", "at": 6, "text": ["가 & <나>", "둘\n줄"], "where": "replace"}])
        s = parsed(self.dst)
        cell = [p.own_text() for p in s.paras if p.where() == "표1 1행1열"]
        self.assertEqual(cell, ["칸 하나", "칸 둘", "가 & <나>", "둘\n줄"])
        x = sec_bytes(self.dst).decode("utf-8")
        self.assertIn('<hp:run charPrIDRef="10"><hp:t>가 &amp; &lt;나&gt;</hp:t></hp:run>', x)
        self.assertIn("<hp:t>둘<hp:lineBreak/>줄</hp:t>", x)
        self.assertIn("가 & <나>", H.read(self.dst))
        self.assertEqual(H.check(self.dst), [])

    def test_dup_text_before_sets_first_t_and_empties_rest(self):
        sec = section().replace(P("첫째 문단", 1000), '<hp:p id="0" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0">'
                                '<hp:run charPrIDRef="1"><hp:t>1. </hp:t></hp:run><hp:run charPrIDRef="2"><hp:t>첫째</hp:t></hp:run></hp:p>')
        make(self.src, sec)
        H.edit(self.src, self.dst, [{"op": "dup", "at": 1, "text": ["앞에 넣은 글"], "where": "before"}])
        s = parsed(self.dst)
        self.assertEqual([p.own_text() for p in s.paras[1:3]], ["앞에 넣은 글", "1. 첫째"])
        x = sec_bytes(self.dst).decode("utf-8")
        self.assertIn('<hp:run charPrIDRef="1"><hp:t>앞에 넣은 글</hp:t></hp:run><hp:run charPrIDRef="2"><hp:t/></hp:run>', x)

    def test_dup_table_block_gets_new_ids(self):
        H.edit(self.src, self.dst, [{"op": "dup", "at": "3"}])
        x = sec_bytes(self.dst).decode("utf-8")
        tbl = re.findall(r'<hp:tbl id="(\d+)" zOrder="(\d+)"', x)
        self.assertEqual(len(tbl), 2)
        self.assertEqual(tbl[0], ("1000", "0"))
        self.assertNotEqual(tbl[1][0], "1000")
        self.assertNotEqual(tbl[1][1], "0")
        s = parsed(self.dst)
        self.assertEqual(len(s.paras), 16)                                         # 표 문단 하나 + 칸 문단 넷 더함
        self.assertEqual(H.check(self.dst), [])

    def test_dup_field_pair_remapped(self):
        H.edit(self.src, self.dst, [{"op": "dup", "at": 8}])
        x = sec_bytes(self.dst).decode("utf-8")
        begins = re.findall(r'<hp:fieldBegin id="(\d+)"', x)
        ends = re.findall(r'<hp:fieldEnd beginIDRef="(\d+)"', x)
        self.assertEqual(len(set(begins)), 2)
        self.assertEqual(begins, ends)                                              # 사본 끝은 사본 시작을 가리킴

    def test_dup_block_range_and_page_break_reset(self):
        out = os.path.join(self.d, "blk.hwpx")
        rep = H.edit(self.src, out, [{"op": "dup", "at": "9-10"}])
        s = parsed(out)
        self.assertEqual([p.own_text() for p in s.paras[9:]], ["새 쪽", "끝 문단", "새 쪽", "끝 문단"])
        self.assertEqual([p.page_break for p in s.paras[9:]], [True, False, False, False])
        self.assertEqual(rep["copied"], [([9, 10], 1, "after")])
        self.refused([{"op": "dup", "at": "9-10", "text": ["x"]}], "하나")
        self.refused([{"op": "dup", "at": "2-4"}], "이어져")

    # ------------------------------------------------------------ 여러 작업 · 거부
    def test_edit_multi_ops_use_original_numbers(self):
        rep = H.edit(self.src, self.dst, [{"op": "del", "at": [2, 5]}, {"op": "dup", "at": 10, "text": ["끝 사본"]},
                                          {"op": "dup", "at": 1, "where": "before", "text": ["맨 앞"]}])
        texts = [p.own_text() for p in parsed(self.dst).paras if p.depth == 0]
        self.assertEqual(texts, ["제목", "맨 앞", "첫째 문단", "바깥", "필드 글자", "새 쪽", "끝 문단", "끝 사본"])
        self.assertEqual(rep["paras"][0], (11, 11))
        d = dict(own_lseg(self.dst))      # 앞에 넣으면 원래 문단도 자리가 바뀜 · 칸 안에서 지운 자리 뒤 빈 문단도
        self.assertEqual((d["제목"], d["맨 앞"], d["첫째 문단"], d["끝 사본"], d["칸 하나"], d[""]), (1, 0, 0, 0, 1, 0))

    def test_refusals(self):
        self.refused([{"op": "del", "at": 0}], "구역 설정")
        self.refused([{"op": "dup", "at": 0}], "구역 설정")
        self.refused([{"op": "del", "at": 7}], "하나는 남아야")
        self.refused([{"op": "del", "at": "4-6"}], "하나는 남아야")
        self.refused([{"op": "del", "at": 2}, {"op": "dup", "at": 2}], "두 작업")
        self.refused([{"op": "del", "at": 3}, {"op": "dup", "at": 4}], "안에 있음")
        self.refused([{"op": "del", "at": 99}], "없는 문단 번호")
        self.refused([{"op": "del", "at": "x"}], "꼴")
        self.refused([{"op": "del", "at": 1, "text": ["x"]}], "del에는")
        self.refused([{"op": "dup", "at": 1, "times": 2, "text": ["x"]}], "함께")
        self.refused([{"op": "dup", "at": 1, "times": 0}], "1 이상")
        self.refused([{"op": "dup", "at": 1, "where": "middle"}], "after")
        self.refused([{"op": "del", "at": 1, "typo": 1}], "모르는 키")
        self.refused([{"op": "move", "at": 1}], "op")
        self.refused([], "목록")
        self.refused([{"op": "dup", "at": 1, "text": ["\x0b"]}], "제어 문자")

    def test_refuse_memo_and_split_field(self):
        memo = P(None, 0, inner='<hp:fieldBegin id="7" type="MEMO"><hp:subList id="">' + P("메모 글", 0) + '</hp:subList></hp:fieldBegin>'
                 '<hp:t>메모 단 글</hp:t><hp:fieldEnd beginIDRef="7"/>')
        split = (P(None, 0, inner='<hp:fieldBegin id="8" type="HYPERLINK"/><hp:t>앞 반</hp:t>')
                 + P(None, 0, inner='<hp:t>뒤 반</hp:t><hp:fieldEnd beginIDRef="8"/>'))
        make(self.src, f'<?xml version="1.0"?><hs:sec {NS}>' + SECP + memo + split + P("끝", 0) + "</hs:sec>")
        with open(self.src, "rb") as f:
            self.orig = f.read()
        rows = H.paras(self.src)
        self.assertEqual(rows[1]["marks"], ["메모"])
        self.refused([{"op": "del", "at": 1}], "메모")
        self.refused([{"op": "dup", "at": 1}], "메모")
        self.refused([{"op": "del", "find": "앞 반"}], "필드 짝")
        self.refused([{"op": "dup", "find": "뒤 반"}], "필드 짝")

    def test_same_file_nfc_preview(self):
        with self.assertRaises(SystemExit):
            H.edit(self.src, self.src, [{"op": "del", "at": 2}])
        self.unchanged()
        nfd = os.path.join(self.d, unicodedata.normalize("NFD", "결과_문단.hwpx"))
        rep = H.edit(self.src, nfd, [{"op": "dup", "at": 1, "text": ["미리보기에 보일 글"]}])
        self.assertEqual(rep["dst"], os.path.join(self.d, "결과_문단.hwpx"))
        self.assertTrue(any(unicodedata.is_normalized("NFC", n) and n.startswith("결과_문단") for n in os.listdir(self.d)))
        with zipfile.ZipFile(rep["dst"]) as z:
            prv = z.read("Preview/PrvText.txt").decode("utf-8")
            names = [(i.filename, i.compress_type) for i in z.infolist()]
        self.assertIn("미리보기에 보일 글", prv)
        with zipfile.ZipFile(self.src) as z:
            self.assertEqual(names, [(i.filename, i.compress_type) for i in z.infolist()])   # 항목 순서·압축 그대로

    def test_bad_xml_is_refused(self):
        make(self.src, section().replace("</hs:sec>", ""))
        with self.assertRaises(SystemExit) as cm:
            H.paras(self.src)
        self.assertIn("문법", str(cm.exception))

    # ------------------------------------------------------------ 교차 확인(12/2)에서 찾은 것
    def test_del_across_sections(self):
        s0 = f'<?xml version="1.0"?><hs:sec {NS}>' + SECP + P("본문가가", 0) + P("본문나나", 0) + P("※ 요령XY", 0) + "</hs:sec>"
        s1 = f'<?xml version="1.0"?><hs:sec {NS}>' + SECP + P("※ 요령XY", 0) + P("본문다다", 0) + "</hs:sec>"
        make(self.src, s0, s1)
        rep = H.edit(self.src, self.dst, [{"op": "del", "find": "※ 요령", "all": True}])
        self.assertEqual([n for n, _ in rep["deleted"]], [3, 5])
        self.assertEqual([p.own_text() for p in E().Section(sec_bytes(self.dst, 0)).paras], ["제목", "본문가가", "본문나나"])
        self.assertEqual([p.own_text() for p in E().Section(sec_bytes(self.dst, 1)).paras], ["제목", "본문다다"])
        self.assertEqual(rep["paras"], {0: (4, 3), 1: (3, 2)})

    def test_same_offset_inserts_follow_document_order(self):
        for k, ops in enumerate(([{"op": "dup", "at": 2, "where": "before", "text": ["B"]}, {"op": "dup", "at": 1, "text": ["A"]}],
                                 [{"op": "dup", "at": 1, "text": ["A"]}, {"op": "dup", "at": 2, "where": "before", "text": ["B"]}])):
            out = os.path.join(self.d, "o%d.hwpx" % k)
            H.edit(self.src, out, ops)
            self.assertEqual([p.own_text() for p in parsed(out).paras[1:5]], ["첫째 문단", "A", "B", "둘째 문단 지울 것"])
        out = os.path.join(self.d, "r.hwpx")
        H.edit(self.src, out, [{"op": "dup", "at": 2, "where": "replace", "text": ["R"]}, {"op": "dup", "at": 1, "text": ["A"]}])
        self.assertEqual([p.own_text() for p in parsed(out).paras[1:4]], ["첫째 문단", "A", "R"])

    def test_replace_keeps_break_on_first_copy_and_before_warns(self):
        rep = H.edit(self.src, self.dst, [{"op": "dup", "at": 9, "text": ["새 글", "둘째"], "where": "replace"}])
        s = parsed(self.dst)
        self.assertEqual([(p.own_text(), p.page_break) for p in s.paras[9:11]], [("새 글", True), ("둘째", False)])
        self.assertEqual(rep["warnings"], [])
        rep = H.edit(self.src, os.path.join(self.d, "b.hwpx"), [{"op": "dup", "at": 9, "where": "before"}])
        self.assertEqual(len(rep["warnings"]), 1)
        self.assertIn("쪽(단) 나눔", rep["warnings"][0])

    def test_single_quoted_attributes_in_copies(self):
        sec = section().replace('<hp:tbl id="1000" zOrder="0"', "<hp:tbl id='1000' zOrder='0'").replace('pageBreak="1"', "pageBreak='1'")
        make(self.src, sec)
        H.edit(self.src, self.dst, [{"op": "dup", "at": 3}, {"op": "dup", "at": 9}])
        x = sec_bytes(self.dst).decode("utf-8")
        tbl = re.findall(r"<hp:tbl id='(\d+)' zOrder='(\d+)'", x)
        self.assertEqual(len(tbl), 2)
        self.assertNotEqual(tbl[0][0], tbl[1][0])
        self.assertNotEqual(tbl[0][1], tbl[1][1])
        self.assertEqual(x.count("pageBreak='1'"), 1)
        self.assertEqual(x.count("pageBreak='0'"), 1)

    def test_zorder_and_id_stay_in_range(self):
        make(self.src, section().replace('<hp:tbl id="1000" zOrder="0"', '<hp:tbl id="2147483647" zOrder="2147483647"'))
        H.edit(self.src, self.dst, [{"op": "dup", "at": 3, "times": 2}])
        x = sec_bytes(self.dst).decode("utf-8")
        tbl = re.findall(r'<hp:tbl id="(\d+)" zOrder="(\d+)"', x)
        self.assertEqual(len(tbl), 3)
        for k in (0, 1):
            vals = [int(t[k]) for t in tbl]
            self.assertEqual(len(set(vals)), 3)
            self.assertTrue(all(0 <= v <= 2147483647 for v in vals))

    def test_new_z_never_reuses_after_overflow(self):
        import types
        ids = E()._Ids([types.SimpleNamespace(ids=set(), zorders={0, 1, 2, 4, 2147483647})])
        self.assertEqual([ids.new_z() for _ in range(3)], [3, 5, 6])

    def test_input_validation(self):
        self.refused([{"op": "dup", "at": 1, "text": [None]}], "글자 목록")
        self.refused([{"op": "dup", "at": 1, "text": [3]}], "글자 목록")
        self.refused([{"op": "del", "find": "첫째", "all": "false"}], "true 또는 false")
        self.refused([{"op": "del", "find": [1]}], "find")
        self.refused([{"op": "dup", "at": 1, "text": ["\ud800"]}], "쓸 수 없는 문자")
        self.refused([{"op": "dup", "at": 1, "text": ["￿"]}], "쓸 수 없는 문자")

    def test_temp_name_never_hits_source(self):
        src = self.dst + ".tmp_read.hwpx"
        shutil.copy(self.src, src)
        H.edit(src, self.dst, [{"op": "del", "at": 2}])
        with open(src, "rb") as f:
            self.assertEqual(f.read(), self.orig)
        self.assertFalse([n for n in os.listdir(self.d) if n.startswith(".hwpxtool_")])

    def test_missing_files_are_clean_errors(self):
        with self.assertRaises(SystemExit) as cm:
            H.paras(os.path.join(self.d, "없음.hwpx"))
        self.assertIn("원본을 열지 못함", str(cm.exception))
        with self.assertRaises(SystemExit) as cm:
            H.edit(self.src, os.path.join(self.d, "없는폴더", "x.hwpx"), [{"op": "del", "at": 2}])
        self.assertIn("결과 폴더가 없음", str(cm.exception))
        for args in (("paras", os.path.join(self.d, "없음.hwpx")), ("del", self.src, os.path.join(self.d, "없는폴더", "x.hwpx"), "--at", "2")):
            rc, out = cli(*args)
            self.assertNotEqual(rc, 0)
            self.assertNotIn("Traceback", out)

    def test_self_check_catches_plan_mismatch(self):
        eng = E()
        orig = eng._copy_seq
        eng._copy_seq = lambda sec, block, text: [(0, "계획과 다른 글")]
        try:
            self.refused([{"op": "dup", "at": 1}], "자체 점검 실패")
        finally:
            eng._copy_seq = orig

    # ------------------------------------------------------------ 명령줄 · 불러 쓰기
    def test_cli(self):
        rc, out = cli("paras", self.src)
        self.assertEqual(rc, 0, out)
        self.assertIn("표1 1행2열", out)
        rc, out = cli("del", self.src, self.dst, "--at", "2")
        self.assertEqual(rc, 0, out)
        self.assertIn("지움 #2", out)
        self.assertIn("문단 수(구역 0, 표 칸 안 포함): 11 → 10", out)
        rc, out = cli("dup", self.src, os.path.join(self.d, "d2.hwpx"), "--at", "1", "--text", "- 대시로 시작", "--text", "둘", "--replace")
        self.assertEqual(rc, 0, out)
        self.assertIn("사본 2개(원래 자리에", out)
        jf = os.path.join(self.d, "ops.json")
        with open(jf, "w", encoding="utf-8") as f:
            json.dump([{"op": "del", "find": "지울 것"}], f, ensure_ascii=False)
        rc, out = cli("edit", self.src, os.path.join(self.d, "e.hwpx"), jf)
        self.assertEqual(rc, 0, out)
        rc, out = cli("del", self.src, os.path.join(self.d, "f.hwpx"), "--find", "문단")
        self.assertNotEqual(rc, 0)
        self.assertNotIn("Traceback", out)
        self.assertFalse(os.path.exists(os.path.join(self.d, "f.hwpx")))
        rc, out = cli("dup", self.src, os.path.join(self.d, "g.hwpx"), "--at", "1", "--times", "2", "--text", "x")
        self.assertNotEqual(rc, 0)
        self.assertNotIn("Traceback", out)
        rc, out = cli("edit", self.src, os.path.join(self.d, "h.hwpx"), os.path.join(self.d, "없는.json"))
        self.assertNotEqual(rc, 0)
        self.assertNotIn("Traceback", out)

    def test_loaded_by_path_from_elsewhere(self):
        """다른 폴더의 스크립트가 hwpxtool을 파일 경로로 불러도(기존 사용법) 새 명령의 엔진을 찾는다."""
        code = ("import importlib.util,sys;sp=importlib.util.spec_from_file_location('hx',sys.argv[1]);m=importlib.util.module_from_spec(sp);"
                "sp.loader.exec_module(m);r=m.edit(sys.argv[2],sys.argv[3],[{'op':'del','at':2}]);print(r['paras'][0], callable(m.fill))")
        r = subprocess.run([sys.executable, "-B", "-c", code, TOOL, self.src, self.dst], capture_output=True, text=True, cwd=self.d)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "(11, 10) True")


if __name__ == "__main__":
    unittest.main(verbosity=1)
