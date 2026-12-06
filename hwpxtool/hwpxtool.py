#!/usr/bin/env python3
"""hwpxtool — 한글 hwpx(·hwtx 서식) 읽기와 '틀 채우기'. 설치 없이 파이썬 표준 라이브러리만 쓴다.

읽기:   본문 문단·표(칸 주소대로 Markdown 표)·글상자·메모([메모])를 순서대로 뽑는다.
채우기: 서식 파일(hwtx/hwpx)의 글자(hp:t 안)만 '옛 글자=>새 글자'로 바꿔 새 hwpx로 저장한다.
        XML을 다시 쓰지 않고 글자만 바꾼다(이름공간·서식·태그 골격 그대로). 못 찾은 글자가 하나라도 있으면 저장하지 않는다.
        바꿀 글자가 한글 안에서 여러 글자 묶음(hp:t)에 걸쳐 있으면 못 찾는다 → 서식에 {{기관명}}처럼 고유한 자리표시를 한 번에 적어 둔다.
        미리보기 글자(Preview/PrvText.txt)는 새 글자로 다시 만든다. 미리보기 그림(PrvImage.png)은 옛 그림 그대로다.
        글자를 바꾼 문단은 줄 배치 기록(hp:linesegarray)을 뺀다 — 한글이 열 때 줄을 다시 잡게(옛 줄 배치가 남으면 글자가 겹치거나 잘려 보임).
        바꾸지 않은 문단·바꾼 문단을 품은 바깥 문단(표가 든 문단)의 기록은 그대로. 빼지 않으려면 --keep-lineseg.
        결과 파일 이름은 NFC로 맞춘다(맥에서 NFD로 받은 이름이 윈도우에서 자모가 풀려 보이지 않게).
        결과를 한글로 열어 보는 확인은 사람이 한다(이 도구로 만든 파일을 한글에서 연 시험은 아직 없음).
점검:   zip 구조·mimetype(맨 앞·무압축)·XML 문법·필수 항목 + 본문에 남은 내부 표시(채우지 않은 {{자리표시}}, '확인 필요'·'추정'·TODO 등).

쓰는 법:
  python3 hwpxtool.py read  문서.hwpx [-o 결과.md]
  python3 hwpxtool.py fill  서식.hwtx 결과.hwpx "옛 글자=>새 글자" ["옛=>새" …] [--keep-lineseg]   # 바꾼 개수를 출력. 못 찾으면 저장 안 함
  python3 hwpxtool.py check 결과.hwpx [--no-markers] [--marker 글자 …]          # 0 이상 없음 · 1 구조 이상 · 2 구조는 맞고 내부 표시 의심
  python3 hwpxtool.py paras 문서.hwpx [--top]                                   # 문단 번호·자리·글자 앞부분(del·dup의 --at 값)
  python3 hwpxtool.py del   원본.hwpx 결과.hwpx --at 5 --at 9-11 --find 글자 [--all] [--keep-lineseg]
  python3 hwpxtool.py dup   원본.hwpx 결과.hwpx --at 31 [--times N | --text 글자 …] [--before | --replace] [--keep-lineseg]
  python3 hwpxtool.py edit  원본.hwpx 결과.hwpx 작업.json [--keep-lineseg]          # 여러 지우기·복제를 원본 번호 기준 한 번에
문단 지우기·복제(구역 XML 일은 같은 폴더 hwpx_paras.py): 바꾼 곳 밖은 바이트 그대로, 자리가 바뀐 문단의 줄 배치 기록을 뺌, 거부 조건에 걸리면 저장 안 함.
작성·수정: 2026-10-06 (처음 공개본) / 2026-11-22 (줄 배치 기록 빼기 · 내부 표시 점검 · 결과 이름 NFC) / 2026-12-02 (문단 지우기·복제)
"""
import os
import re
import sys
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape


def local(tag):
    return tag.rsplit("}", 1)[-1]


def section_names(z):
    return sorted((n for n in z.namelist() if re.fullmatch(r"Contents/section\d+\.xml", n)), key=lambda n: int(re.search(r"\d+", n).group()))


# ------------------------------------------------------------------ 읽기
def t_text(t):
    s = t.text or ""
    for c in t:
        name = local(c.tag)
        if name == "tab":
            s += "\t"
        elif name == "lineBreak":
            s += "\n"
        elif name in ("nbSpace", "fwSpace"):  # 묶음 빈칸·고정폭 빈칸
            s += " "
        elif name == "hyphen":
            s += "-"
        s += c.tail or ""
    return s


class Reader:
    def para(self, p, out, flat):
        buf, after = [], []
        self._walk(p, buf, after)
        s = "".join(buf)
        if s.strip():
            out.append(s.rstrip())
        for kind, el in after:
            if kind == "tbl":
                self.table(el, out, flat)
            elif kind == "memo":
                sub = []
                self.block(el, sub, True)
                if sub:
                    out.append("[메모] " + " / ".join(x.replace("\n", " ") for x in sub))
            else:  # 글상자 등 subList
                self.block(el, out, flat)

    def _walk(self, node, buf, after):
        for ch in node:
            name = local(ch.tag)
            if name == "t":
                buf.append(t_text(ch))
            elif name == "tbl":
                after.append(("tbl", ch))
            elif name == "fieldBegin" and ch.get("type") == "MEMO":
                after.append(("memo", ch))
            elif name in ("subList", "p"):
                after.append(("sub", ch))
            else:
                self._walk(ch, buf, after)

    def block(self, node, out, flat):
        if local(node.tag) == "p":
            self.para(node, out, flat)
            return
        for ch in node:
            if local(ch.tag) == "p":
                self.para(ch, out, flat)
            else:
                self.block(ch, out, flat)

    def table(self, tbl, out, flat):
        rows, cols = int(tbl.get("rowCnt", 0)), int(tbl.get("colCnt", 0))
        cells = []
        for tc in self._direct_cells(tbl):
            addr = span = None
            sub = []
            for ch in tc:
                n = local(ch.tag)
                if n == "cellAddr" and ch.get("colAddr") is not None and ch.get("rowAddr") is not None:
                    addr = (int(ch.get("colAddr")), int(ch.get("rowAddr")))
                elif n == "cellSpan":
                    span = (int(ch.get("colSpan", 1)), int(ch.get("rowSpan", 1)))
                elif n == "subList":
                    self.block(ch, sub, True)
            text = " <br> ".join(x.replace("\n", " <br> ") for x in sub).replace("|", "\\|").strip()
            cells.append((addr, text))
        if flat:
            out.append("[표: " + " / ".join(t for _, t in cells if t) + "]")
            return
        if not rows or not cols or any(a is None or not (0 <= a[0] < cols and 0 <= a[1] < rows) for a, _ in cells):
            out.append("[표] " + " | ".join(t for _, t in cells))
            return
        grid = [[""] * cols for _ in range(rows)]
        for (c, r), t in cells:
            grid[r][c] = t
        out += ["", "| " + " | ".join(grid[0]) + " |", "|" + "---|" * cols] + ["| " + " | ".join(r) + " |" for r in grid[1:]] + [""]

    @staticmethod
    def _direct_cells(tbl):
        """이 표의 칸만(안쪽 표의 칸 제외): tbl > tr > tc."""
        return [tc for tr in tbl if local(tr.tag) == "tr" for tc in tr if local(tc.tag) == "tc"]


def read(path):
    out = []
    r = Reader()
    with zipfile.ZipFile(path) as z:
        for n in section_names(z):
            root = ET.fromstring(z.read(n))
            for ch in root:
                if local(ch.tag) == "p":
                    r.para(ch, out, False)
                else:
                    r.block(ch, out, False)
    return "\n".join(out).rstrip() + "\n"


# ------------------------------------------------------------------ 채우기
T_RE = re.compile(r"(<hp:t(?:\s[^>]*)?>)(.*?)(</hp:t>)", re.S)


def same_file(a, b):
    """같은 파일인가 — 경로 글자 비교에 더해 실제 파일(장치·i-node)로도 본다(맥처럼 대소문자를 안 가리는 디스크에서 Form.hwpx = form.hwpx)."""
    return os.path.realpath(a) == os.path.realpath(b) or (os.path.exists(a) and os.path.exists(b) and os.path.samefile(a, b))


P_OPEN = re.compile(r"<hp:p(?=[\s>/])[^>]*?(/?)>")
P_CLOSE = "</hp:p>"
LSEG_RE = re.compile(r"<hp:linesegarray(?:\s[^>]*)?>.*?</hp:linesegarray>|<hp:linesegarray(?:\s[^>]*)?/>", re.S)


def para_spans(xml):
    """문단(hp:p) 자리 [(시작, 끝)] — 안쪽 문단(표 칸·글상자)도 따로. 끝 = '</hp:p>' 뒤."""
    spans, stack, i = [], [], 0
    while True:
        m = P_OPEN.search(xml, i)
        c = xml.find(P_CLOSE, i)
        if m and (c < 0 or m.start() < c):
            if m.group(1):          # <hp:p …/> 빈 문단
                spans.append((m.start(), m.end()))
            else:
                stack.append(m.start())
            i = m.end()
        elif c >= 0:
            if stack:
                spans.append((stack.pop(), c + len(P_CLOSE)))
            i = c + len(P_CLOSE)
        else:
            return spans


def drop_lineseg(xml, offsets):
    """offsets(바꾼 글자 자리)가 든 가장 안쪽 문단마다 그 문단 자신의 줄 배치 기록을 뺀다(안쪽 문단의 기록·바깥 문단의 기록은 그대로).
    돌려줌: (새 xml, 뺀 개수)."""
    spans = para_spans(xml)
    cut = set()
    for o in offsets:
        own = [sp for sp in spans if sp[0] <= o < sp[1]]
        if not own:
            continue
        ps, pe = max(own)                                          # 가장 안쪽(시작이 가장 늦은) 문단
        inner = [sp for sp in spans if ps < sp[0] and sp[1] <= pe]
        for m in LSEG_RE.finditer(xml, ps, pe):
            if not any(a <= m.start() < b for a, b in inner):
                cut.add((m.start(), m.end()))
    for a, b in sorted(cut, reverse=True):
        xml = xml[:a] + xml[b:]
    return xml, len(cut)


def nfc_name(path):
    """결과 파일 이름(마지막 이름만)을 NFC로 — 폴더 이름은 그대로."""
    d, b = os.path.split(path)
    return os.path.join(d, unicodedata.normalize("NFC", b))


def fill(src, dst, pairs, keep_lineseg=False, stats=None):
    """pairs: [(옛, 새)] — hp:t 안 글자에서만 바꾼다. 못 찾은 항목이 있으면 예외(저장 안 함).
    글자를 바꾼 문단은 줄 배치 기록을 뺀다(keep_lineseg=True면 그대로). 결과 이름은 NFC로 — stats(dict)를 주면 {'dst': 실제 결과 경로, 'lineseg': 뺀 개수}."""
    dst = nfc_name(dst)
    if same_file(src, dst):
        raise SystemExit("결과 파일이 서식(원본)과 같은 파일 — 원본은 덮어쓰지 않는다")
    if not pairs:
        raise SystemExit("바꿀 글자가 없다 — '옛 글자=>새 글자'를 하나 이상")
    if any(len(pr) != 2 or not pr[0] for pr in pairs):
        raise SystemExit("바꿀 글자는 '옛 글자=>새 글자' 모양이어야 하고, 옛 글자는 비어 있으면 안 된다")
    hits = {o: 0 for o, _ in pairs}
    new_of = {escape(o): escape(n) for o, n in pairs}
    olds = {escape(o): o for o, _ in pairs}
    ONE = re.compile("|".join(re.escape(e) for e in sorted(new_of, key=len, reverse=True)))  # 원본 글자 기준 한 번에 — 긴 것 먼저
    with zipfile.ZipFile(src) as zin:
        infos = zin.infolist()
        data = {i.filename: zin.read(i.filename) for i in infos}
    dropped = 0
    for n in [i.filename for i in infos if re.fullmatch(r"Contents/section\d+\.xml", i.filename)]:
        xml = data[n].decode("utf-8")
        out, changed, last, pos = [], [], 0, 0
        for m in T_RE.finditer(xml):
            body = m.group(2)
            # 태그(<hp:tab/> 등)는 건드리지 않고 글자 부분만 바꿈
            parts = re.split(r"(<[^>]+>)", body)
            for i, part in enumerate(parts):
                if part.startswith("<"):
                    continue
                def one(k):
                    hits[olds[k.group(0)]] += 1
                    return new_of[k.group(0)]
                parts[i] = ONE.sub(one, part)
            new = m.group(1) + "".join(parts) + m.group(3)
            out.append(xml[last:m.start()])
            pos += m.start() - last
            if new != m.group(0):
                changed.append(pos)                              # 새 xml에서 바뀐 글자 묶음 자리
            out.append(new)
            pos += len(new)
            last = m.end()
        out.append(xml[last:])
        xml = "".join(out)
        if changed and not keep_lineseg:
            xml, k = drop_lineseg(xml, changed)
            dropped += k
        data[n] = xml.encode("utf-8")
    missing = [o for o, c in hits.items() if c == 0]
    if missing:
        raise SystemExit(f"못 찾은 글자(저장 안 함): {missing}")
    # 미리보기 글자 다시 만들기(한글은 앞부분 글자를 넣어 둠)
    if "Preview/PrvText.txt" in data:
        tmp = dst + ".tmp_read.hwpx"
        _write(tmp, infos, data)
        prv = read(tmp)
        os.remove(tmp)
        data["Preview/PrvText.txt"] = hancom_preview(prv)[:1000].encode("utf-8")
    _write(dst, infos, data)
    if stats is not None:
        stats.update(dst=dst, lineseg=dropped)
    return hits


def hancom_preview(md):
    """read() 결과를 한글이 쓰는 미리보기 모양으로: 표 한 줄 = '<칸><칸>…', 구분 줄·빈 줄은 뺌."""
    lines = []
    for s in md.splitlines():
        if re.fullmatch(r"\|(---\|)+", s) or not s.strip():
            continue
        if s.startswith("| ") and s.endswith(" |"):
            cells = [c.strip().replace(" <br> ", " ") for c in re.split(r"(?<!\\) \| ", s[2:-2])]
            s = "".join(f"<{c}>" for c in cells)
        lines.append(s)
    return "\r\n".join(lines)


def _write(dst, infos, data):
    with zipfile.ZipFile(dst, "w") as zout:
        for i in infos:  # 원래 순서·압축 방식 유지(mimetype은 맨 앞·무압축)
            zi = zipfile.ZipInfo(i.filename, date_time=i.date_time)
            zi.compress_type = i.compress_type
            zi.external_attr = i.external_attr
            zout.writestr(zi, data[i.filename])


# ------------------------------------------------------------------ 문단 지우기·복제 (2026-12-02)
# 구역 XML을 다루는 일은 같은 폴더의 hwpx_paras.py가 맡고, 여기서는 패키지(zip)·미리보기·이름·원본 보호만 한다.
OP_KEYS = {"op", "at", "find", "all", "times", "text", "where"}


def _paras_engine():
    """같은 폴더의 hwpx_paras.py — 문단 명령을 쓸 때만 불러온다(이 파일을 경로로 불러 쓰는 스크립트에 영향 없게)."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hwpx_paras.py")
    mod = sys.modules.get("hwpx_paras")
    if mod is None or os.path.abspath(getattr(mod, "__file__", "")) != path:
        import importlib.util
        spec = importlib.util.spec_from_file_location("hwpx_paras", path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["hwpx_paras"] = mod
        spec.loader.exec_module(mod)
    return mod


def _load_sections(path):
    """패키지를 읽어 (infos, data, [(구역 이름, Section)]) — 문단 번호는 구역 차례대로 이어 붙인다."""
    E = _paras_engine()
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            data = {i.filename: z.read(i.filename) for i in infos}
            names = section_names(z)
    except (OSError, zipfile.BadZipFile) as e:
        raise SystemExit(f"원본을 열지 못함: {path} — {e}")
    secs, no = [], 0
    for k, n in enumerate(names):
        try:
            s = E.Section(data[n], sec=k, first_no=no)
        except E.EditError as e:
            raise SystemExit(f"{n}: {e}")
        no += len(s.paras)
        secs.append((n, s))
    return infos, data, secs


def paras(path):
    """문단 목록 — [{'no', 'sec', 'depth', 'where', 'text', 'marks'}]. 번호는 del·dup·edit의 --at 값."""
    _, _, secs = _load_sections(path)
    out = []
    for _, s in secs:
        for p in s.paras:
            marks = []
            if "구역 설정" in p.flags and p.depth == 0:
                marks.append("구역 설정")
            if p.page_break:
                marks.append("쪽 나눔")
            if p.tables:
                marks.append("표 %d" % p.tables)
            if "메모" in p.flags:
                marks.append("메모")
            out.append({"no": p.no, "sec": s.sec, "depth": p.depth, "where": p.where(), "text": p.own_text(), "marks": marks})
    return out


def format_paras(rows, top=False):
    secs = {r["sec"] for r in rows}
    lines = ["번호  자리  글자(자기 글자 앞부분 — 표 칸 안 글자는 칸 문단에)"]
    for r in rows:
        if top and r["depth"]:
            continue
        where = ("구역%d " % r["sec"] if len(secs) > 1 else "") + r["where"]
        text = r["text"].replace("\n", "⏎").replace("\t", "→")
        text = (text[:50] + "…") if len(text) > 50 else (text or "(빈 문단)")
        marks = "".join("[%s] " % m for m in r["marks"])
        lines.append("%4d  %s%s  %s%s" % (r["no"], "  " * r["depth"], where, marks, text))
    return "\n".join(lines)


def _as_list(v):
    return [] if v is None else list(v) if isinstance(v, (list, tuple)) else [v]


def _build_ops(E, sections, specs):
    """작업 사양(dict) 목록 → Op 목록. 사양: {"op": "del"|"dup", "at": 번호·"12-15"·목록, "find": 글자·목록, "all": bool,
    "times": 정수, "text": [글자…], "where": "after"|"before"|"replace"} — 번호는 모두 원본 기준."""
    if not isinstance(specs, list) or not specs:
        raise E.EditError("작업은 하나 이상의 목록이어야 함")
    ops = []
    for k, sp in enumerate(specs):
        if not isinstance(sp, dict) or sp.get("op") not in ("del", "dup"):
            raise E.EditError("작업 %d: \"op\"는 \"del\" 또는 \"dup\"" % (k + 1))
        bad = set(sp) - OP_KEYS
        if bad:
            raise E.EditError("작업 %d: 모르는 키 %s" % (k + 1, sorted(bad)))
        finds = _as_list(sp.get("find"))
        if not _as_list(sp.get("at")) and not finds:
            raise E.EditError("작업 %d: 문단을 고르는 at 또는 find가 없음" % (k + 1))
        if not isinstance(sp.get("all", False), bool):
            raise E.EditError("작업 %d: all은 true 또는 false" % (k + 1))
        if any(not isinstance(f, str) for f in finds):
            raise E.EditError("작업 %d: find는 글자(목록)" % (k + 1))
        many = sp.get("all", False)
        picked = E.resolve(sections, at=[str(x) for x in _as_list(sp.get("at"))])
        for f in finds:
            picked += E.resolve(sections, find=str(f), many=many)
        picked = sorted({id(p): p for p in picked}.values(), key=lambda p: p.no)
        if sp["op"] == "del":
            if set(sp) - {"op", "at", "find", "all"}:
                raise E.EditError("작업 %d: del에는 times·text·where를 쓰지 않음" % (k + 1))
            ops.append(E.Op("del", picked))
            continue
        if "times" in sp and "text" in sp:
            raise E.EditError("작업 %d: times와 text는 함께 쓰지 않음" % (k + 1))
        texts = None if "text" not in sp else _as_list(sp["text"])
        if texts is not None and any(not isinstance(t, str) for t in texts):
            raise E.EditError("작업 %d: text는 글자 목록(null·숫자 안 됨)" % (k + 1))
        times = sp.get("times", 1)
        if isinstance(times, bool) or not isinstance(times, int):
            raise E.EditError("작업 %d: times는 정수" % (k + 1))
        ops.append(E.Op("dup", picked, times=times, texts=texts, where=sp.get("where", "after")))
    return ops


def edit(src, dst, specs, keep_lineseg=False, stats=None):
    """문단 지우기·복제(specs — _build_ops 설명). 번호는 원본 기준으로 한 번에 푼다. 할 수 없으면 SystemExit(저장 안 함).
    돌려줌: 보고 dict {'deleted': [(번호, 글자)], 'copied': [([번호…], 사본 수, 자리)], 'lineseg': 기록 뺀 문단 수,
    'warnings': [...], 'paras': {구역: (전, 후)}, 'dst': 실제 결과 경로}."""
    dst = nfc_name(dst)
    if same_file(src, dst):
        raise SystemExit("결과 파일이 원본과 같은 파일 — 원본은 덮어쓰지 않는다")
    if not os.path.isdir(os.path.dirname(os.path.abspath(dst))):
        raise SystemExit(f"결과 폴더가 없음: {os.path.dirname(os.path.abspath(dst))}")
    E = _paras_engine()
    infos, data, secs = _load_sections(src)
    sections = [s for _, s in secs]
    try:
        pl = E.plan(sections, _build_ops(E, sections, specs))
        new, rep = E.apply(pl, keep_lineseg=keep_lineseg)
    except E.EditError as e:
        raise SystemExit(f"{e} — 저장 안 함")
    for n, s in secs:
        if s.sec in new:
            data[n] = new[s.sec]
    _save_with_preview(dst, infos, data)
    rep["dst"] = dst
    if stats is not None:
        stats.update(rep)
    return rep


def _save_with_preview(dst, infos, data):
    """미리보기 글자(Preview/PrvText.txt)를 새 본문으로 다시 만들고 저장 — fill과 같은 방식."""
    if "Preview/PrvText.txt" in data:
        import tempfile
        fd, tmp = tempfile.mkstemp(prefix=".hwpxtool_", suffix=".hwpx", dir=os.path.dirname(os.path.abspath(dst)))
        os.close(fd)                                   # 새로 만든 빈 이름 — 다른 파일(원본 포함)을 덮어쓸 일이 없음
        try:
            _write(tmp, infos, data)
            prv = read(tmp)
        finally:
            os.remove(tmp)
        data["Preview/PrvText.txt"] = hancom_preview(prv)[:1000].encode("utf-8")
    _write(dst, infos, data)


def _report_lines(rep):
    out = []
    for no, text in rep["deleted"]:
        out.append("지움 #%d %s" % (no, (text[:40] or "(빈 문단)").replace("\n", "⏎")))
    for nos, n, where in rep["copied"]:
        rng = "#%d" % nos[0] if len(nos) == 1 else "#%d-%d" % (nos[0], nos[-1])
        out.append("복제 %s → 사본 %d개(%s)" % (rng, n, {"after": "뒤에", "before": "앞에", "replace": "원래 자리에, 원래 문단은 뺌"}[where]))
    for sec, (a, b) in sorted(rep["paras"].items()):
        out.append("문단 수(구역 %d, 표 칸 안 포함): %d → %d" % (sec, a, b))
    out.append("줄 배치 기록 뺀 문단(자리 바뀐 문단, 사본 빼고): %d" % rep["lineseg"])
    out += ["주의: " + w for w in rep["warnings"]]
    return out


def _cli_paras(cmd, argv):
    """명령 paras·del·dup·edit."""
    import argparse
    import json
    ap = argparse.ArgumentParser(prog="hwpxtool.py " + cmd, allow_abbrev=False)
    if cmd == "paras":
        ap.add_argument("doc")
        ap.add_argument("--top", action="store_true", help="본문 맨 위 문단만(표 칸 안 문단 빼고)")
        a = ap.parse_args(argv)
        print(format_paras(paras(a.doc), top=a.top))
        return 0
    ap.add_argument("src")
    ap.add_argument("dst")
    if cmd == "edit":
        ap.add_argument("ops", help="작업 목록 JSON 파일")
    else:
        ap.add_argument("--at", action="append", default=[], help="문단 번호 또는 범위(12-15) — paras로 봄")
        ap.add_argument("--find", action="append", default=[], help="자기 글자에 이 글자가 든 문단")
        ap.add_argument("--all", action="store_true", help="--find가 여러 문단에 맞아도 모두")
        if cmd == "dup":
            ap.add_argument("--times", type=int, help="사본 수(기본 1)")
            ap.add_argument("--text", action="append", help="사본마다 넣을 글자(여러 번 = 사본 여러 개)")
            g = ap.add_mutually_exclusive_group()
            g.add_argument("--before", action="store_true", help="원래 문단 앞에")
            g.add_argument("--replace", action="store_true", help="원래 문단 자리에(원래 문단은 뺌)")
    ap.add_argument("--keep-lineseg", action="store_true", help="자리 바뀐 문단의 줄 배치 기록을 빼지 않음(사본 자신의 기록은 늘 뺌)")
    a = ap.parse_args(argv)
    if cmd == "edit":
        try:
            with open(a.ops, encoding="utf-8") as f:
                specs = json.load(f)
        except (OSError, ValueError) as e:
            raise SystemExit(f"작업 파일을 읽지 못함: {e}")
    else:
        sp = {"op": cmd, "at": a.at, "find": a.find, "all": a.all}
        if cmd == "dup":
            if a.times is not None and a.text:
                raise SystemExit("--times와 --text는 함께 쓰지 않음")
            if a.text:
                sp["text"] = a.text
            if a.times is not None:
                sp["times"] = a.times
            sp["where"] = "before" if a.before else "replace" if a.replace else "after"
        specs = [sp]
    rep = edit(a.src, a.dst, specs, keep_lineseg=a.keep_lineseg)
    if rep["dst"] != a.dst:
        print("결과 이름을 NFC로 맞춤: " + rep["dst"])
    print("\n".join(_report_lines(rep)) + (" (--keep-lineseg)" if a.keep_lineseg else ""))
    return 0


# ------------------------------------------------------------------ 점검
# 제출본에 남으면 안 되는 내부 표시(누구나 쓰는 일반 낱말만 — 회사·사람 이름은 넣지 않는다). --marker로 더하고 --no-markers로 끈다.
MARKERS = ["확인 필요", "검토 필요", "추정", "(내부)", "[내부]", "TODO", "TBD", "FIXME", "XXX", "??"]
PLACEHOLDER = re.compile(r"\{\{[^{}\n]{0,40}\}\}")


def markers(path, extra=()):
    """본문(read 결과)에서 내부 표시를 찾는다 → [(줄 번호, 찾은 것, 그 줄 앞부분)]. 채우지 않은 {{자리표시}}도."""
    found = []
    words = list(MARKERS) + [w for w in extra if w]
    for no, line in enumerate(read(path).splitlines(), 1):
        hit = [m.group(0) for m in PLACEHOLDER.finditer(line)] + [w for w in words if w in line]
        for h in dict.fromkeys(hit):
            found.append((no, h, line.strip()[:60]))
    return found


def check(path):
    problems = []
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        if not infos:
            return ["빈 zip"]
        if infos[0].filename != "mimetype":
            problems.append("첫 항목이 mimetype이 아님")
        elif infos[0].compress_type != zipfile.ZIP_STORED:
            problems.append("mimetype이 압축됨")
        elif z.read("mimetype") != b"application/hwp+zip":
            problems.append("mimetype 값이 다름: %r" % z.read("mimetype"))
        if z.testzip():
            problems.append("zip CRC 오류")
        for i in infos:
            if i.filename.endswith((".xml", ".hpf", ".rdf")):
                try:
                    ET.fromstring(z.read(i.filename))
                except ET.ParseError as e:
                    problems.append(f"XML 오류 {i.filename}: {e}")
        need = {"version.xml", "Contents/header.xml", "Contents/content.hpf", "META-INF/container.xml"}
        lack = need - set(z.namelist())
        if lack:
            problems.append(f"필수 항목 없음: {sorted(lack)}")
        if not section_names(z):
            problems.append("구역(section) 없음")
    return problems


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    cmd = sys.argv[1]
    if cmd == "read":
        text = read(sys.argv[2])
        if "-o" in sys.argv and sys.argv.index("-o") + 1 >= len(sys.argv):
            sys.exit("-o 뒤에 결과 파일 경로가 필요하다")
        if "-o" in sys.argv:
            o = sys.argv[sys.argv.index("-o") + 1]
            if same_file(sys.argv[2], o):
                sys.exit("-o 결과 파일이 입력(원본)과 같은 파일 — 원본은 덮어쓰지 않는다")
            open(o, "w", encoding="utf-8").write(text)
        else:
            sys.stdout.write(text)
    elif cmd == "fill":
        args = [a for a in sys.argv[4:] if a != "--keep-lineseg"]
        if len(sys.argv) < 5 or not args:
            sys.exit('쓰는 법: hwpxtool.py fill 서식.hwtx 결과.hwpx "옛 글자=>새 글자" ["옛=>새" …] [--keep-lineseg]')
        pairs = [tuple(a.split("=>", 1)) for a in args]
        st = {}
        print(fill(sys.argv[2], sys.argv[3], pairs, keep_lineseg="--keep-lineseg" in sys.argv[4:], stats=st))
        if st["dst"] != sys.argv[3]:
            print("결과 이름을 NFC로 맞춤: " + st["dst"])
        print("줄 배치 기록 뺀 문단: %d" % st["lineseg"] + (" (--keep-lineseg)" if "--keep-lineseg" in sys.argv[4:] else ""))
    elif cmd == "check":
        rest = sys.argv[3:]
        extra = [rest[i + 1] for i, a in enumerate(rest) if a == "--marker" and i + 1 < len(rest)]
        p = check(sys.argv[2])
        if p:
            print("\n".join(p))
            sys.exit(1)
        mk = [] if "--no-markers" in rest else markers(sys.argv[2], extra)
        if mk:
            print("구조 이상 없음 · 내부 표시 의심 %d곳(제출 전에 지우거나 맞는지 확인):" % len(mk))
            for no, h, line in mk:
                print(f"  {no}줄 「{h}」 — {line}")
            sys.exit(2)
        print("이상 없음")
        sys.exit(0)
    elif cmd in ("paras", "del", "dup", "edit"):
        sys.exit(_cli_paras(cmd, sys.argv[2:]))
    else:
        print(__doc__)
        sys.exit(1)
