#!/usr/bin/env python3
"""hwpx_paras — hwpx 구역 XML(Contents/section*.xml) 하나의 문단 구조를 읽고, 문단을 지우거나 복제한다.

바이트 그대로 고친다: 지운 곳, 넣은 곳, 줄 배치 기록을 뺀 곳 말고는 원본 바이트와 같다(XML을 다시 쓰지 않음).
패키지(zip)·파일·미리보기 글자는 모른다 — hwpxtool.py가 맡는다. 파이썬 표준 라이브러리만(xml.parsers.expat).

  Section(data, sec, first_no)   구역 하나의 문단 나무(문단마다 번호·바이트 자리·그릇·자기 글자)
  resolve(sections, sel)         번호·범위·글자로 문단 고르기
  plan(sections, ops)            작업 목록 → 점검(거부 조건·겹침) → Plan
  apply(plan, keep_lineseg)      Plan → 구역마다 새 바이트 + 보고(저장 전 자체 점검 포함)

작성·수정: 2026-12-02 (처음 — 문단 지우기·복제)
"""
import bisect
import re
import xml.parsers.expat
from xml.sax.saxutils import escape

PARA_NS = ("http://www.hancom.co.kr/hwpml/2011/paragraph", "http://www.hancom.co.kr/hwpml/2016/paragraph")
# 여는 태그 하나(따옴표 안 '>'도 견딤). group(1) = '/'면 빈 요소
STAG = re.compile(rb'<[^\s/>]+(?:\s+[^\s=/>]+\s*=\s*(?:"[^"]*"|\'[^\']*\'))*\s*(/?)>')
# 지우거나 복제하면 한글 구조가 깨질 수 있어 거부하는 요소(문단 안 어디에 있든) — 이름은 보고용
BLOCK = {"secPr": "구역 설정", "colPr": "단 설정", "header": "머리말", "footer": "꼬리말", "pageNum": "쪽 번호",
         "pageNumCtrl": "쪽 번호 제어", "pageHiding": "감추기", "newNum": "새 번호", "masterPage": "바탕쪽"}
CONTAINER_KIND = {"tc": "표", "drawText": "글상자", "header": "머리말", "footer": "꼬리말", "footNote": "각주",
                  "endNote": "미주", "memo": "메모"}
T_CHILD = {"tab": "\t", "lineBreak": "\n", "nbSpace": " ", "fwSpace": " ", "hyphen": "-"}
MAX_ID = 2147483647


class EditError(ValueError):
    """작업을 할 수 없음 — 저장하지 않는다(메시지는 사람이 읽는 문장)."""


class Elem:
    __slots__ = ("local", "start", "stag_end", "end", "etag_start", "sc")

    def __init__(self, local, start, stag_end, sc):
        self.local, self.start, self.stag_end, self.sc = local, start, stag_end, sc
        self.end = self.etag_start = None


class Container:
    """문단을 담는 그릇 — 구역 맨 위(본문) 또는 subList(표 칸·글상자·머리말 …)."""
    __slots__ = ("start", "kind", "owner", "paras", "cell", "tbl")

    def __init__(self, start, kind, owner):
        self.start, self.kind, self.owner, self.paras = start, kind, owner, []
        self.cell = None     # 표 칸이면 [행, 열](cellAddr를 읽은 뒤 채움)
        self.tbl = None      # 표 칸이면 구역 안 표 번호(1부터)


class Para:
    __slots__ = ("no", "sec", "elem", "container", "parent", "depth", "own_t", "own_runs", "own_lseg", "text",
                 "flags", "fbegin", "fend", "tables", "page_break", "nested")

    def __init__(self, sec, elem, container, parent, depth):
        self.no, self.sec, self.elem, self.container, self.parent, self.depth = None, sec, elem, container, parent, depth
        self.own_t, self.own_runs, self.own_lseg = [], [], []
        self.text, self.flags, self.fbegin, self.fend = [], set(), set(), set()
        self.tables, self.page_break, self.nested = 0, False, 0

    @property
    def start(self):
        return self.elem.start

    @property
    def end(self):
        return self.elem.end

    def own_text(self):
        return "".join(self.text)

    def inside(self, other):
        """이 문단이 other 문단 안(표 칸 등)에 있는가."""
        return self.sec is other.sec and other.start < self.start and self.end <= other.end

    def where(self):
        c = self.container
        if c.owner is None:
            return "본문"
        if c.kind == "표" and c.cell:
            return "표%d %d행%d열" % (c.tbl or 0, c.cell[0] + 1, c.cell[1] + 1)
        return c.kind


def _split(name):
    uri, _, local = name.rpartition(" ")
    return uri, local


class Section:
    """구역 XML 바이트 하나 — expat로 읽어 문단마다 바이트 자리를 잡는다(XML 문법이 틀리면 EditError)."""

    def __init__(self, data, sec=0, first_no=0):
        self.data, self.sec = data, sec
        self.paras, self.containers = [], []
        self.objs = []        # 개체(표·그림·필드 …): id 또는 zOrder가 있는 요소(문단·subList 제외)
        self.fends = []       # fieldEnd 요소(사본에서 beginIDRef를 같이 바꿈)
        self.ids, self.zorders = set(), set()
        self._parse()
        for k, p in enumerate(self.paras):
            p.no = first_no + k
        starts = sorted(p.start for p in self.paras)
        for p in self.paras:          # 안쪽 문단 수(표 칸·글상자 안)
            p.nested = bisect.bisect_left(starts, p.end) - bisect.bisect_right(starts, p.start)

    # ---------------------------------------------------------------- 읽기
    def _parse(self):
        d = self.data
        px = xml.parsers.expat.ParserCreate(namespace_separator=" ")
        stack, cstack, pstack, tstack, tcstack = [], [], [], [], []   # 요소·그릇·문단·표 번호·표 칸
        cur_t = [None]
        tbl_no = [0]

        def start(name, attrs):
            uri, local = _split(name)
            i = px.CurrentByteIndex
            m = STAG.match(d, i)
            if not m:
                raise EditError("여는 태그를 읽지 못함(%d바이트 자리)" % i)
            el = Elem(local, i, m.end(), m.group(1) == b"/")
            owner = pstack[-1] if pstack else None
            if not stack and local == "sec":
                c = Container(i, "본문", None)
                self.containers.append(c)
                cstack.append(c)
            elif local == "subList":
                kind = "안쪽"
                for anc in reversed(stack):
                    if anc[0].local in CONTAINER_KIND:
                        kind = CONTAINER_KIND[anc[0].local]
                        break
                    if anc[0].local == "fieldBegin":
                        kind = "메모" if anc[1].get("type") == "MEMO" else "필드"
                        break
                    if anc[0].local == "p":
                        break
                c = Container(i, kind, owner)
                if stack and stack[-1][0].local == "tc":
                    c.cell, c.tbl = tcstack[-1], (tstack[-1] if tstack else None)
                self.containers.append(c)
                cstack.append(c)
            elif local == "p" and uri in PARA_NS:
                if not cstack:
                    raise EditError("문단이 구역(hs:sec) 밖에 있음")
                p = Para(self, el, cstack[-1], owner, len(pstack))
                p.page_break = attrs.get("pageBreak") == "1" or attrs.get("columnBreak") == "1"
                cstack[-1].paras.append(p)
                self.paras.append(p)
                pstack.append(p)
            elif local == "t" and owner is not None:
                owner.own_t.append(el)
                cur_t[0] = owner
            elif local in T_CHILD and cur_t[0] is not None:
                cur_t[0].text.append(T_CHILD[local])
            elif local == "run" and owner is not None:
                owner.own_runs.append(el)
            elif local == "linesegarray" and owner is not None:
                owner.own_lseg.append(el)
            elif local == "tbl":
                tbl_no[0] += 1
                tstack.append(tbl_no[0])
                if owner is not None:
                    owner.tables += 1
            elif local == "tc":
                tcstack.append([0, 0])
            elif local == "cellAddr" and tcstack:
                tcstack[-1][:] = [int(attrs.get("rowAddr", 0)), int(attrs.get("colAddr", 0))]
            if local in BLOCK:
                for q in pstack:
                    q.flags.add(BLOCK[local])
            if local == "fieldBegin":
                for q in pstack:
                    q.fbegin.add(attrs.get("id", ""))
                    if attrs.get("type") == "MEMO":
                        q.flags.add("메모")
            elif local == "fieldEnd":
                for q in pstack:
                    q.fend.add(attrs.get("beginIDRef", ""))
                self.fends.append(el)
            if local not in ("p", "subList") and ((attrs.get("id", "").isdigit() and attrs.get("id") != "0") or "zOrder" in attrs):
                self.objs.append(el)
            if local not in ("p", "subList") and attrs.get("id", "").isdigit():
                self.ids.add(int(attrs["id"]))
            if attrs.get("zOrder", "").lstrip("-").isdigit():
                self.zorders.add(int(attrs["zOrder"]))
            stack.append((el, attrs))

        def end(name):
            el, attrs = stack.pop()
            i = px.CurrentByteIndex
            if el.sc:
                el.end = el.stag_end
            else:
                el.etag_start = i
                el.end = d.index(b">", i) + 1
            local = el.local
            if local == "p" and pstack and pstack[-1].elem is el:
                pstack.pop()
            elif local == "subList" or (local == "sec" and not stack):
                cstack.pop()
            elif local == "t":
                cur_t[0] = None
            elif local == "tbl":
                tstack.pop()
            elif local == "tc":
                tcstack.pop()

        def chars(s):
            if cur_t[0] is not None:
                cur_t[0].text.append(s)

        px.StartElementHandler, px.EndElementHandler, px.CharacterDataHandler = start, end, chars
        try:
            px.Parse(d, True)
        except xml.parsers.expat.ExpatError as e:
            raise EditError("구역 XML 문법 오류: %s" % e)

    # ---------------------------------------------------------------- 사본 만들기
    def prefix_of(self, el):
        """요소 이름의 접두어(b'hp:' 등) — 새로 넣는 hp:t·hp:lineBreak에 같은 접두어를 쓴다."""
        name = re.match(rb"<([^\s/>]+)", self.data[el.start:el.stag_end]).group(1)
        return name[:name.index(b":") + 1] if b":" in name else b""


# -------------------------------------------------------------------- 고르기
def _num_range(v):
    s = str(v).strip().lstrip("#")
    m = re.fullmatch(r"(\d+)(?:\s*-\s*(\d+))?", s)
    if not m:
        raise EditError("문단 번호는 12 또는 12-15 꼴이어야 함: %r" % v)
    a, b = int(m.group(1)), int(m.group(2) or m.group(1))
    if b < a:
        raise EditError("범위의 끝이 시작보다 작음: %r" % v)
    return a, b


def all_paras(sections):
    return [p for s in sections for p in s.paras]


def resolve(sections, at=(), find=None, many=False):
    """at: 번호·'12-15' 목록, find: 자기 글자에 든 글자. 문서 순서로 돌려줌. 없으면 EditError."""
    ps = all_paras(sections)
    got = []
    for v in at:
        a, b = _num_range(v)
        if b >= len(ps):
            raise EditError("없는 문단 번호: %s (문단은 0~%d)" % (v, len(ps) - 1))
        got += ps[a:b + 1]
    if find is not None:
        if find == "":
            raise EditError("--find 글자가 비어 있음 — 빈 문단은 번호(--at)로 고른다")
        hit = [p for p in ps if find in p.own_text()]
        if not hit:
            raise EditError("자기 글자에 「%s」가 든 문단이 없음" % find)
        if len(hit) > 1 and not many:
            raise EditError("「%s」가 든 문단이 %d개(%s) — 모두면 --all, 하나면 번호로" % (find, len(hit), ", ".join("#%d" % p.no for p in hit)))
        got += hit
    out, seen = [], set()
    for p in got:
        if id(p) not in seen:
            seen.add(id(p))
            out.append(p)
    return sorted(out, key=lambda p: p.no)


# -------------------------------------------------------------------- 계획
class Op:
    __slots__ = ("kind", "paras", "times", "texts", "where")

    def __init__(self, kind, paras, times=1, texts=None, where="after"):
        self.kind, self.paras, self.times, self.texts, self.where = kind, paras, times, texts, where


class Plan:
    def __init__(self, sections, ops):
        self.sections, self.ops = sections, ops
        self.warnings = []


def _refuse(p, what):
    if p.flags:
        raise EditError("#%d 문단은 %s을(를) 품고 있어 %s 않음" % (p.no, "·".join(sorted(p.flags)), what))
    if p.fbegin != p.fend:
        raise EditError("#%d 문단의 필드 짝이 문단 밖에 있어 %s 않음" % (p.no, what))


def plan(sections, ops):
    """ops: Op 목록(문단은 resolve로 고른 원본 문단). 점검만 하고 바꾸지 않는다."""
    if not ops:
        raise EditError("할 작업이 없음")
    claimed = {}
    for k, op in enumerate(ops):
        if not op.paras:
            raise EditError("작업 %d: 고른 문단이 없음" % (k + 1))
        if op.kind == "del":
            for p in op.paras:
                _refuse(p, "지우지")
        elif op.kind == "dup":
            blk = op.paras
            c = blk[0].container
            idx = [c.paras.index(p) if p.container is c else -1 for p in blk]
            if -1 in idx or idx != list(range(idx[0], idx[0] + len(blk))):
                raise EditError("작업 %d: 복제할 문단 묶음은 같은 자리(본문·같은 칸)에 이어져 있어야 함" % (k + 1))
            for p in blk:
                _refuse(p, "복제하지")
            if op.texts is not None and len(blk) != 1:
                raise EditError("작업 %d: 글자 넣기(--text)는 문단 하나를 복제할 때만" % (k + 1))
            if op.where not in ("after", "before", "replace"):
                raise EditError("작업 %d: 넣을 자리는 after·before·replace" % (k + 1))
            n = len(op.texts) if op.texts is not None else op.times
            if not isinstance(n, int) or n < 1:
                raise EditError("작업 %d: 사본 수는 1 이상" % (k + 1))
        else:
            raise EditError("모르는 작업: %r" % op.kind)
        for p in op.paras:
            if id(p) in claimed:
                raise EditError("#%d 문단을 두 작업이 가리킴(작업 %d·%d)" % (p.no, claimed[id(p)][0] + 1, k + 1))
            claimed[id(p)] = (k, p)
    picked = [p for _, p in claimed.values()]
    for p in picked:
        for q in picked:
            if p is not q and p.inside(q):
                raise EditError("#%d 문단이 함께 고른 #%d 문단 안에 있음 — 바깥 문단만 고른다" % (p.no, q.no))
    # 그릇에 문단이 하나도 안 남는지
    left = {}
    for op in ops:
        c = op.paras[0].container
        left.setdefault(id(c), [c, len(c.paras)])
        if op.kind == "del":
            for p in op.paras:
                left.setdefault(id(p.container), [p.container, len(p.container.paras)])[1] -= 1
        elif op.where == "replace":
            n = len(op.texts) if op.texts is not None else op.times
            left[id(c)][1] += n * len(op.paras) - len(op.paras)
    for c, n in left.values():
        if n <= 0:
            where = op_where(c)
            raise EditError("%s의 문단을 모두 지우게 됨 — 그릇마다 문단이 하나는 남아야 함" % where)
    pl = Plan(sections, ops)
    for op in ops:
        if op.kind == "del":
            for p in op.paras:
                if p.page_break:
                    pl.warnings.append("#%d 문단의 쪽(단) 나눔도 함께 없어짐 — 다음 문단이 앞 쪽에 이어 붙을 수 있음" % p.no)
        elif op.where == "before" and op.paras[0].page_break:
            pl.warnings.append("#%d 문단은 쪽(단) 나눔으로 시작 — 앞에 넣은 사본은 앞 쪽 끝에 붙음(바꿔 넣기면 첫 사본이 나눔을 이어받음)" % op.paras[0].no)
    return pl


def op_where(c):
    if c.owner is None:
        return "본문"
    if c.kind == "표" and c.cell:
        return "표%d %d행%d열 칸" % (c.tbl or 0, c.cell[0] + 1, c.cell[1] + 1)
    return c.kind


# -------------------------------------------------------------------- 적용
class _Ids:
    """사본 개체에 줄 새 번호 — 문서 전체에서 안 쓴 값(2^31 - 1 이하)."""

    def __init__(self, sections):
        self.used = set().union(*(s.ids for s in sections))
        self.zused = set().union(*(s.zorders for s in sections))
        self.z = max(self.zused or {-1})

    def new_id(self):
        n = max([x for x in self.used if x <= MAX_ID] or [999999999]) + 1
        if n > MAX_ID:
            n = 1000000000
            while n in self.used:
                n += 1
        self.used.add(n)
        return n

    def new_z(self):
        self.z += 1
        if self.z > MAX_ID:
            self.z = 0
        while self.z in self.zused:          # 매번 — 넘침 뒤 0부터 올라갈 때 쓰던 값을 다시 주지 않게
            self.z += 1
        self.zused.add(self.z)
        return self.z


AFTER, BEFORE, REPLACE = 0, 1, 2   # 같은 바이트 자리에 사본이 둘 들어갈 때 차례(앞 문단 「뒤에」 → 뒤 문단 「앞에」·「바꿔 넣기」 — 문서 차례)


def _apply_edits(data, edits, a=0, b=None):
    """edits [(시작, 끝, 새 바이트[, 차례])]를 data[a:b]에 한 번에 — 겹치면 EditError."""
    b = len(data) if b is None else b
    out, pos = [], a
    for x in sorted(edits, key=lambda x: (x[0], x[1], x[3] if len(x) > 3 else AFTER)):
        s, e, new = x[0], x[1], x[2]
        if s < pos or not (a <= s <= e <= b):
            raise EditError("내부 오류: 고칠 자리가 겹침(%d~%d)" % (s, e))
        out += [data[pos:s], new]
        pos = e
    out.append(data[pos:b])
    return b"".join(out)


def _norm_text(text):
    if not isinstance(text, str):
        raise EditError("넣을 글자는 문자열이어야 함: %r" % (text,))
    bad = [ch for ch in text if (ord(ch) < 32 and ch not in "\t\n\r") or 0xD800 <= ord(ch) <= 0xDFFF or ord(ch) in (0xFFFE, 0xFFFF)]
    if bad:
        raise EditError("넣을 글자에 XML에 쓸 수 없는 문자(제어 문자 등 %r)가 있음" % bad[0])
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _t_body(text, pre):
    lines = _norm_text(text).split("\n")
    return (b"<" + pre + b"lineBreak/>").join(escape(x).encode("utf-8") for x in lines)


def _text_edits(sec, p, text):
    """사본 문단의 자기 글자를 text로: 첫 글자 묶음에 넣고 나머지 글자 묶음은 비움. 글자 묶음이 없으면 첫 run에 넣는다."""
    d = sec.data
    if p.own_t:
        pre = sec.prefix_of(p.own_t[0])
        body = _t_body(text, pre)
        edits = []
        for k, t in enumerate(p.own_t):
            open_ = d[t.start:t.stag_end]
            if t.sc:
                open_ = open_[:-2].rstrip() + b">"
            name = re.match(rb"<([^\s/>]+)", open_).group(1)
            content = body if k == 0 else b""
            new = open_ + content + b"</" + name + b">" if content else open_[:-1].rstrip() + b"/>"
            edits.append((t.start, t.end, new))
        return edits
    if not p.own_runs:
        raise EditError("#%d 문단에 글자 묶음(run)이 없어 글자를 넣을 수 없음" % p.no)
    r = p.own_runs[0]
    pre = sec.prefix_of(r)
    body = _t_body(text, pre)
    if not body:
        return []
    t = b"<" + pre + b"t>" + body + b"</" + pre + b"t>"
    if r.sc:
        open_ = d[r.start:r.stag_end][:-2].rstrip() + b">"
        name = re.match(rb"<([^\s/>]+)", open_).group(1)
        return [(r.start, r.end, open_ + t + b"</" + name + b">")]
    return [(r.etag_start, r.etag_start, t)]


BREAK_RE = re.compile(rb'(\s(?:pageBreak|columnBreak)\s*=\s*)(["\'])1\2')
ID_RE = re.compile(rb'(\sid\s*=\s*)(["\'])(\d+)\2')
Z_RE = re.compile(rb'(\szOrder\s*=\s*)(["\'])(-?\d+)\2')
REF_RE = re.compile(rb'(\sbeginIDRef\s*=\s*)(["\'])(\d+)\2')


def _copy(sec, block, text, ids, keep_break=False):
    """문단 묶음의 사본 바이트 하나 — 자기 줄 배치 기록 뺌, 쪽·단 나눔 0(keep_break면 그대로), 개체 id·zOrder 새 번호, (text면) 글자 바꿈."""
    d, a, b = sec.data, block[0].start, block[-1].end
    edits = []
    for p in block:
        for ls in p.own_lseg:
            edits.append((ls.start, ls.end, b""))
        tag = d[p.start:p.elem.stag_end]
        new = tag if keep_break else BREAK_RE.sub(rb"\g<1>\g<2>0\g<2>", tag)
        if new != tag:
            edits.append((p.start, p.elem.stag_end, new))
    remap = {}
    for o in sec.objs:
        if a <= o.start < b:
            tag = d[o.start:o.stag_end]

            def nid(m):
                if m.group(3) == b"0":
                    return m.group(0)
                n = str(ids.new_id()).encode()
                remap[m.group(3)] = n
                return m.group(1) + m.group(2) + n + m.group(2)
            tag = ID_RE.sub(nid, tag, count=1)
            tag = Z_RE.sub(lambda m: m.group(1) + m.group(2) + str(ids.new_z()).encode() + m.group(2), tag, count=1)
            edits.append((o.start, o.stag_end, tag))
    for fe in sec.fends:
        if a <= fe.start < b:
            tag = d[fe.start:fe.stag_end]
            new = REF_RE.sub(lambda m: m.group(1) + m.group(2) + remap.get(m.group(3), m.group(3)) + m.group(2), tag, count=1)
            if new != tag:
                edits.append((fe.start, fe.stag_end, new))
    if text is not None:
        edits += _text_edits(sec, block[0], text)
    return _apply_edits(d, edits, a, b)


def _copy_seq(sec, block, text):
    """사본 하나가 만들 문단 차례 [(깊이, 자기 글자)] — 자체 점검용."""
    out = []
    for q in sec.paras:
        if block[0].start <= q.start < block[-1].end:
            out.append((q.depth, _norm_text(text) if text is not None and q is block[0] else q.own_text()))
    return out


def _affected(pos, container, removed):
    """pos 자리에서 문단이 빠지거나 들어오면 자리가 바뀌는 문단: 같은 그릇의 pos 뒤 문단 + 그릇을 품은 문단과 그 뒤 문단(위로 끝까지)."""
    out = []
    c = container
    while True:
        out += [q for q in c.paras if q.start >= pos and id(q) not in removed]
        if c.owner is None:
            return out
        out.append(c.owner)
        pos = c.owner.end
        c = c.owner.container


def _expected(sec, skips, inserts):
    """계획대로라면 새 구역의 문단 차례 [(깊이, 자기 글자)] — 원본 차례에서 뺄 범위를 건너뛰고 넣을 자리에 사본 차례를 끼움."""
    ins = sorted(inserts, key=lambda x: (x[0], x[1]))
    out, k = [], 0
    for p in sec.paras:
        while k < len(ins) and ins[k][0] <= p.start:
            out += ins[k][2]
            k += 1
        if not any(a <= p.start < b for a, b in skips):
            out.append((p.depth, p.own_text()))
    for x in ins[k:]:
        out += x[2]
    return out


def apply(pl, keep_lineseg=False):
    """Plan → ({구역 번호: 새 바이트}, 보고). 새 바이트를 다시 읽어 문단 차례(깊이·자기 글자)가 계획과 같은지 본다(다르면 EditError)."""
    ids = _Ids(pl.sections)
    per, removed, affected, skips, inserts = {}, {}, {}, {}, {}
    rep = {"deleted": [], "copied": [], "lineseg": 0, "warnings": list(pl.warnings), "paras": {}}
    for op in pl.ops:
        if op.kind == "del" or op.where == "replace":
            for p in op.paras:                                   # 문단마다 제 구역(한 작업이 여러 구역에 걸칠 수 있음)
                removed.setdefault(p.sec.sec, set()).add(id(p))
    for op in pl.ops:
        if op.kind == "del":
            for p in op.paras:
                n = p.sec.sec
                per.setdefault(n, []).append((p.start, p.end, b""))
                skips.setdefault(n, []).append((p.start, p.end))
                affected.setdefault(n, []).extend(_affected(p.start, p.container, removed.get(n, set())))
                rep["deleted"].append((p.no, p.own_text()))
            continue
        blk = op.paras
        s = blk[0].sec
        n = s.sec
        texts = op.texts if op.texts is not None else [None] * op.times
        copies = b"".join(_copy(s, blk, t, ids, keep_break=(op.where == "replace" and k == 0)) for k, t in enumerate(texts))
        seq = [x for t in texts for x in _copy_seq(s, blk, t)]
        ed = per.setdefault(n, [])
        if op.where == "after":
            pos, rank = blk[-1].end, AFTER
            ed.append((pos, pos, copies, rank))
        elif op.where == "before":
            pos, rank = blk[0].start, BEFORE
            ed.append((pos, pos, copies, rank))
        else:
            pos, rank = blk[0].start, REPLACE
            ed.append((blk[0].start, blk[-1].end, copies))
            skips.setdefault(n, []).append((blk[0].start, blk[-1].end))
        inserts.setdefault(n, []).append((pos, rank, seq))
        affected.setdefault(n, []).extend(_affected(pos, blk[0].container, removed.get(n, set())))
        rep["copied"].append(([p.no for p in blk], len(texts), op.where))
    out = {}
    for s in pl.sections:
        if s.sec not in per:
            continue
        ed = per[s.sec]
        if not keep_lineseg:
            seen = set()
            for q in affected.get(s.sec, []):
                if id(q) in seen:
                    continue
                seen.add(id(q))
                if q.own_lseg:
                    rep["lineseg"] += 1
                for ls in q.own_lseg:
                    ed.append((ls.start, ls.end, b""))
        new = _apply_edits(s.data, ed)
        chk = Section(new, s.sec)
        want = _expected(s, skips.get(s.sec, []), inserts.get(s.sec, []))
        got = [(p.depth, p.own_text()) for p in chk.paras]
        if len(got) != len(want):
            raise EditError("자체 점검 실패: 구역 %d 문단 수 %d ≠ 예상 %d — 저장 안 함" % (s.sec, len(got), len(want)))
        if got != want:
            k = next(i for i, (x, y) in enumerate(zip(got, want)) if x != y)
            raise EditError("자체 점검 실패: 구역 %d의 %d번째 문단이 계획과 다름(%r ≠ %r) — 저장 안 함" % (s.sec, k, got[k][1][:20], want[k][1][:20]))
        rep["paras"][s.sec] = (len(s.paras), len(chk.paras))
        out[s.sec] = new
    return out, rep
