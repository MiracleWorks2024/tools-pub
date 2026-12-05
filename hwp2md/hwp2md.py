#!/usr/bin/env python3
"""hwp2md — 한글(HWP 5.x 바이너리 .hwp/.hwt) 본문 글자를 Markdown으로 뽑는다. 설치 없이 파이썬 표준 라이브러리만 쓴다.

- 읽는 것: 본문 문단, 표(칸 주소대로 Markdown 표, 표 안 표는 한 줄), 글상자(본문 흐름에), 메모([메모]),
  머리말·꼬리말·각주([머리말] 등 표시 — 시험 표본에 글자 있는 것이 없어 미검증), 미리보기 글자(PrvText).
- 못 읽는 것(종료 코드 2, 이유 출력): 암호 문서, 배포용 문서(본문 암호화), HWP 3.x(한글 97까지) 형식, DRM 문서.
  이때 미리보기 글자(PrvText, 앞부분 일부)는 --prvtext로 볼 수 있고, --out-dir이면 그것만 담은 .md를 남긴다("부분").
- 원본은 읽기만 한다. --out-dir이 원본 폴더 안이면 쓰지 않고 멈춘다.
- 서식(글꼴·색·줄 간격), 그림 속 글자, 수식은 버린다 — 내용 확인용이다.

쓰는 법:
  python3 hwp2md.py 문서.hwp                       # 글자를 화면에
  python3 hwp2md.py 문서.hwp -o 문서.md             # 파일로
  python3 hwp2md.py --info 문서.hwp                 # 판·속성·스트림 목록
  python3 hwp2md.py --prvtext 문서.hwp              # 한글이 저장 때 넣은 미리보기 글자
  python3 hwp2md.py --check 문서.hwp …              # 미리보기 글자와 대조(검증용): 대조율·글자 수·칸 주소 위치·파일
  python3 hwp2md.py --batch 폴더 --out-dir 결과폴더    # 폴더 안 .hwp/.hwt 전부(하위 폴더 구조 그대로)
종료 코드: 0 정상 / 1 오류(손상 파일 등) / 2 지원하지 않는 문서가 하나 이상

근거: 한글과컴퓨터 공개 문서 "한글 문서 파일 형식 5.0"(레코드 구조·PARA_TEXT 제어 문자·표 개체)과
      MS-CFB(복합 파일 형식)의 구조. 표 칸 주소의 위치는 8·6바이트 두 곳을 보고 맞는 쪽을 고른다(아래 cell_addr_offset).
      본 제품은 한글과컴퓨터의 한/글 문서 파일(.hwp) 공개 문서를 참고하여 개발하였습니다.
시험: 한컴오피스 설치본의 hwp·hwt 서식 317개 — 오류 0, 문단 글자 전수 대조 317/317, 미리보기 글자 대조 296/297(1개는 글상자 순서만 다름).
작성·수정: 2026-10-06 (처음 공개본)
"""
import argparse
import difflib
import os
import struct
import sys
import unicodedata
import zlib

# ------------------------------------------------------------------ 복합 파일(OLE/CFB)
CFB_SIG = b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1"
MAXREG = 0xFFFFFFFA  # 이보다 작아야 일반 섹터 번호
NOSTREAM = 0xFFFFFFFF


class CFB:
    """MS-CFB 읽기 전용 구현(표준 라이브러리만). 스트림 경로는 'BodyText/Section0' 형식."""

    def __init__(self, data):
        if data[:8] != CFB_SIG:
            raise ValueError("복합 파일(OLE)이 아님")
        self.d = data
        self.ssz = 1 << struct.unpack_from("<H", data, 0x1E)[0]
        self.mssz = 1 << struct.unpack_from("<H", data, 0x20)[0]
        nfat = struct.unpack_from("<I", data, 0x2C)[0]
        dir_start = struct.unpack_from("<I", data, 0x30)[0]
        self.cutoff = struct.unpack_from("<I", data, 0x38)[0]
        mfat_start, n_mfat, difat_start, n_difat = struct.unpack_from("<IIII", data, 0x3C)
        difat = list(struct.unpack_from("<109I", data, 0x4C))
        per = self.ssz // 4 - 1
        s, seen = difat_start, set()
        while s < MAXREG and n_difat > 0 and s not in seen:
            seen.add(s)
            vals = struct.unpack_from("<%dI" % (per + 1), data, self._off(s))
            difat.extend(vals[:per])
            s, n_difat = vals[per], n_difat - 1
        self.fat = []
        for fs in [x for x in difat if x < MAXREG][:nfat]:
            self.fat.extend(struct.unpack_from("<%dI" % (self.ssz // 4), data, self._off(fs)))
        raw = self._chain_bytes(dir_start, self.fat, big=True)
        self.entries = []
        for i in range(len(raw) // 128):
            e = raw[i * 128:(i + 1) * 128]
            nlen = struct.unpack_from("<H", e, 64)[0]
            name = e[:max(0, nlen - 2)].decode("utf-16-le", "replace")
            left, right, child = struct.unpack_from("<III", e, 68)
            start = struct.unpack_from("<I", e, 116)[0]
            size = struct.unpack_from("<Q", e, 120)[0]
            if self.ssz == 512:
                size &= 0xFFFFFFFF
            self.entries.append({"name": name, "type": e[66], "left": left, "right": right, "child": child, "start": start, "size": size})
        root = self.entries[0]
        self.mini = self._chain_bytes(root["start"], self.fat, big=True)[:root["size"]] if root["start"] < MAXREG else b""
        self.minifat = []
        if n_mfat and mfat_start < MAXREG:
            mf = self._chain_bytes(mfat_start, self.fat, big=True)
            self.minifat = list(struct.unpack_from("<%dI" % (len(mf) // 4), mf, 0))
        self.paths = {}
        self._walk(root["child"], "", set())

    def _off(self, s):
        return (s + 1) * self.ssz

    def _chain(self, start, table):
        out, s, seen = [], start, set()
        while s < MAXREG:
            if s in seen or s >= len(table):
                raise ValueError("섹터 체인이 끊기거나 순환함")
            seen.add(s)
            out.append(s)
            s = table[s]
        return out

    def _chain_bytes(self, start, table, big):
        if big:
            return b"".join(self.d[self._off(s):self._off(s) + self.ssz] for s in self._chain(start, table))
        return b"".join(self.mini[s * self.mssz:(s + 1) * self.mssz] for s in self._chain(start, table))

    def _walk(self, idx, prefix, seen):
        if idx == NOSTREAM or idx >= len(self.entries) or idx in seen:
            return
        seen.add(idx)
        e = self.entries[idx]
        self._walk(e["left"], prefix, seen)
        path = prefix + e["name"]
        if e["type"] == 2:
            self.paths[path] = e
        elif e["type"] == 1:
            self.paths[path + "/"] = e
            self._walk(e["child"], path + "/", seen)
        self._walk(e["right"], prefix, seen)

    def streams(self):
        return sorted(p for p in self.paths if not p.endswith("/"))

    def read(self, path):
        e = self.paths[path]
        if e["size"] < self.cutoff:
            return self._chain_bytes(e["start"], self.minifat, big=False)[:e["size"]]
        return self._chain_bytes(e["start"], self.fat, big=True)[:e["size"]]


# ------------------------------------------------------------------ HWP 5 레코드
TAG_PARA_HEADER, TAG_PARA_TEXT, TAG_CTRL_HEADER, TAG_LIST_HEADER, TAG_TABLE = 66, 67, 71, 72, 77
CHAR_CTRL = {0, 10, 13, 24, 25, 26, 27, 28, 29, 30, 31}  # 1칸짜리 제어 문자, 나머지(1~9·11~23 중 위 제외)는 8칸
FLAG_NAMES = ["압축", "암호", "배포용", "스크립트", "DRM", "XML템플릿", "문서이력", "전자서명", "공인인증서암호", "전자서명예비", "공인인증서DRM", "CCL", "모바일최적화", "개인정보보안", "변경추적", "공공누리", "동영상", "차례필드"]


class Unsupported(Exception):
    pass


class Node:
    __slots__ = ("tag", "lvl", "data", "kids")

    def __init__(self, tag, lvl, data):
        self.tag, self.lvl, self.data, self.kids = tag, lvl, data, []


def iter_records(buf):
    i, n = 0, len(buf)
    while i + 4 <= n:
        h = struct.unpack_from("<I", buf, i)[0]
        i += 4
        tag, lvl, size = h & 0x3FF, (h >> 10) & 0x3FF, (h >> 20) & 0xFFF
        if size == 0xFFF:
            size = struct.unpack_from("<I", buf, i)[0]
            i += 4
        yield tag, lvl, buf[i:i + size]
        i += size


def build_tree(buf):
    root = Node(-1, -1, b"")
    stack = [root]
    for tag, lvl, data in iter_records(buf):
        node = Node(tag, lvl, data)
        while stack[-1].lvl >= lvl:
            stack.pop()
        stack[-1].kids.append(node)
        stack.append(node)
    return root


def para_text(data):
    units = struct.unpack("<%dH" % (len(data) // 2), data[:len(data) // 2 * 2])
    out, i, n = [], 0, len(units)
    while i < n:
        c = units[i]
        if c >= 32:
            out.append(c)
            i += 1
        elif c in CHAR_CTRL:
            if c == 10:
                out.append(0x0A)
            elif c in (30, 31):
                out.append(0x20)
            elif c == 24:
                out.append(0x2D)
            i += 1
        else:  # 인라인·확장 제어: 8칸(16바이트)
            if c == 9:
                out.append(0x09)
            i += 8
    return struct.pack("<%dH" % len(out), *out).decode("utf-16-le", "replace")


def ctrl_id(data):
    return data[:4][::-1].decode("latin-1") if len(data) >= 4 else ""


class HwpDoc:
    def __init__(self, path):
        self.path = path
        with open(path, "rb") as f:
            data = f.read()
        if data[:17] == b"HWP Document File" and data[:8] != CFB_SIG:
            raise Unsupported("HWP 3.x 이전 형식(복합 파일 아님)")
        self.cfb = CFB(data)
        if "FileHeader" not in self.cfb.paths:
            raise Unsupported("FileHeader 스트림 없음 — 한글 5.x 문서가 아님")
        fh = self.cfb.read("FileHeader")
        if not fh.startswith(b"HWP Document File"):
            raise Unsupported("FileHeader 서명이 다름")
        v = struct.unpack_from("<I", fh, 32)[0]
        self.version = "%d.%d.%d.%d" % ((v >> 24) & 0xFF, (v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF)
        self.flags = struct.unpack_from("<I", fh, 36)[0]
        self.compressed = bool(self.flags & 1)
        self.cell_addr_offset = None  # 8(실제 파일에서 흔함) 또는 6(문서 표기) — 표본으로 결정
        self.notes = []

    def flag_list(self):
        return [name for b, name in enumerate(FLAG_NAMES) if self.flags >> b & 1]

    def prvtext(self):
        if "PrvText" not in self.cfb.paths:
            return ""
        return self.cfb.read("PrvText").decode("utf-16-le", "replace").rstrip("\x00")

    def sections(self):
        if self.flags & 2:
            raise Unsupported("암호가 걸린 문서")
        if self.flags & 4:
            raise Unsupported("배포용 문서(본문 ViewText 암호화)")
        if self.flags & 16 or self.flags & (1 << 10):
            raise Unsupported("DRM 문서")
        names = sorted((p for p in self.cfb.streams() if p.startswith("BodyText/Section")), key=lambda p: int(p.rsplit("Section", 1)[1] or 0))
        if not names:
            raise Unsupported("BodyText 구역이 없음")
        for p in names:
            raw = self.cfb.read(p)
            yield zlib.decompress(raw, -15) if self.compressed else raw

    # ---------------------------------------------------------- 그리기(Markdown)
    def text(self):
        out = []
        for buf in self.sections():
            root = build_tree(buf)
            self._children(root, out, flat=False)
        return "\n".join(out).rstrip() + "\n"

    def _children(self, node, out, flat):
        for k in node.kids:
            if k.tag == TAG_PARA_HEADER:
                self._para(k, out, flat)
            elif k.tag == TAG_CTRL_HEADER:
                self._ctrl(k, out, flat)
            elif k.kids:
                self._children(k, out, flat)

    def _para(self, node, out, flat):
        txt = ""
        ctrls, memos = [], []
        for k in node.kids:
            if k.tag == TAG_PARA_TEXT:
                txt = para_text(k.data)
            elif k.tag == TAG_CTRL_HEADER:
                ctrls.append(k)
            elif k.tag == TAG_PARA_HEADER:  # 메모 문단 — 마지막 구역 끝에 MEMO_LIST(93)·LIST_HEADER와 함께 붙음
                memos.append(k)
        if txt.strip():
            out.append(txt.rstrip())
        for c in ctrls:
            self._ctrl(c, out, flat)
        for m in memos:
            sub = []
            self._para(m, sub, flat=True)
            if sub:
                out.append("[메모] " + " / ".join(s.replace("\n", " ") for s in sub))

    def _ctrl(self, node, out, flat):
        cid = ctrl_id(node.data)
        if cid == "tbl ":
            self._table(node, out, flat)
            return
        label = {"head": "머리말", "foot": "꼬리말", "fn  ": "각주", "en  ": "미주", "tcmt": "숨은 설명"}.get(cid)
        sub = []
        self._children(node, sub, flat)
        if not sub:
            return
        if label:
            out.append(f"[{label}] " + " / ".join(s.replace("\n", " ") for s in sub))
        else:  # 글상자 등 그리기 개체 — 본문 흐름에 그대로
            out.extend(sub)

    def _cell_addr(self, data, rows, cols):
        cands = [self.cell_addr_offset] if self.cell_addr_offset else [8, 6]
        for off in cands:
            if len(data) >= off + 8:
                col, row, cs, rs = struct.unpack_from("<HHHH", data, off)
                if col < cols and row < rows and 1 <= cs <= cols and 1 <= rs <= rows:
                    if self.cell_addr_offset is None:
                        self.cell_addr_offset = off
                    return col, row, cs, rs
        return None

    def _table(self, node, out, flat):
        rows = cols = 0
        cells = []  # [addr or None, [줄…]]
        for k in node.kids:
            if k.tag == TAG_TABLE and len(k.data) >= 8:
                rows, cols = struct.unpack_from("<HH", k.data, 4)
            elif k.tag == TAG_LIST_HEADER:
                cells.append([self._cell_addr(k.data, rows, cols) if rows and cols else None, []])
                for kk in k.kids:  # 칸 문단이 LIST_HEADER의 자식으로 오는 경우도 받음(보통은 형제)
                    if kk.tag == TAG_PARA_HEADER:
                        self._para(kk, cells[-1][1], flat=True)
            elif k.tag == TAG_PARA_HEADER and cells:
                self._para(k, cells[-1][1], flat=True)
        texts = [" <br> ".join(s.replace("\n", " <br> ") for s in lines).replace("|", "\\|").strip() for _, lines in cells]
        if flat:  # 표 안의 표 — 한 줄로
            out.append("[표: " + " / ".join(t for t in texts if t) + "]")
            return
        if not rows or not cols or any(a is None for a, _ in cells):
            self.notes.append(f"표 칸 주소를 못 읽어 순서대로 나열함(행 {rows}·열 {cols}·칸 {len(cells)})")
            out.append("[표] " + " | ".join(texts))
            return
        grid = [[""] * cols for _ in range(rows)]
        for (addr, _), t in zip(cells, texts):
            col, row, cs, rs = addr
            grid[row][col] = t
        out.append("")
        out.append("| " + " | ".join(grid[0]) + " |")
        out.append("|" + "---|" * cols)
        for r in grid[1:]:
            out.append("| " + " | ".join(r) + " |")
        out.append("")


# ------------------------------------------------------------------ 검증(미리보기 글자 대조)
def norm(s):
    return "".join(ch for ch in s if ch.isalnum())


def coverage(prv, text):
    """미리보기 글자(정규화) 중 추출 결과에 같은 순서로 있는 비율."""
    a, b = norm(prv), norm(text)[: max(20000, len(norm(prv)) * 4)]
    if not a:
        return None
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    return sum(m.size for m in sm.get_matching_blocks()) / len(a)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*")
    ap.add_argument("-o", "--output")
    ap.add_argument("--info", action="store_true")
    ap.add_argument("--prvtext", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--batch")
    ap.add_argument("--out-dir")
    a = ap.parse_args()
    files = list(a.files)
    if not files and not a.batch:
        ap.print_usage()
        return 1
    if a.batch and not os.path.isdir(a.batch):
        sys.exit(f"--batch 폴더가 없음: {a.batch}")
    if a.batch and not (a.out_dir or a.check or a.info or a.prvtext):
        sys.exit("--batch 는 --out-dir 와 함께 쓴다(또는 --check·--info·--prvtext) — 화면에 이어 붙이면 파일 구분이 없어진다")
    if a.batch:
        for dp, dns, fns in os.walk(a.batch):
            dns.sort()
            files += [os.path.join(dp, f) for f in sorted(fns) if f.lower().endswith((".hwp", ".hwt"))]
    if a.output and len(files) > 1:
        sys.exit("-o 는 파일 하나일 때만 쓴다 — 여러 개면 --out-dir 를 쓴다")
    if a.output and files and os.path.exists(a.output) and any(os.path.exists(f) and os.path.samefile(a.output, f) for f in files):
        sys.exit(f"-o 결과 파일이 입력(원본)과 같은 파일 — 원본은 덮어쓰지 않는다: {a.output}")
    if a.out_dir:
        # 대소문자를 안 가리는 디스크(맥 기본)에서 Src/out = src/out 이므로 글자를 맞춰(NFC·casefold) 비교한다 — 안전한 쪽으로 더 막는다
        key = lambda p: unicodedata.normalize("NFC", os.path.realpath(p)).casefold()
        od = key(a.out_dir)
        for src in [a.batch] + [os.path.dirname(os.path.abspath(f)) for f in a.files]:
            if src and (od + os.sep).startswith(key(src) + os.sep):
                sys.exit(f"결과 폴더가 원본 폴더 안에 있음 — 원본 쪽에는 쓰지 않는다: {a.out_dir}")
    used = set()  # 대소문자·한글 자모 정규화(NFC/NFD) 차이로 같은 파일이 되는 경우까지 막음(맥 파일 시스템)

    def dest(f):
        """결과 파일 경로 — --batch면 하위 폴더 구조를 그대로 따라 만들어 같은 이름끼리 덮어쓰지 않게."""
        if a.batch and os.path.abspath(f).startswith(os.path.abspath(a.batch) + os.sep):
            rel = os.path.splitext(os.path.relpath(f, a.batch))[0] + ".md"
        else:
            rel = os.path.splitext(os.path.basename(f))[0] + ".md"
        p, n = os.path.join(a.out_dir, rel), 2
        while unicodedata.normalize("NFC", p).lower() in used:
            p, n = os.path.join(a.out_dir, os.path.splitext(rel)[0] + f"_{n}.md"), n + 1
        used.add(unicodedata.normalize("NFC", p).lower())
        os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
        return p

    rc = 0
    for f in files:
        doc = None
        try:
            doc = HwpDoc(f)
            if a.info:
                print(f"{f}\n  판 {doc.version} · 속성 {', '.join(doc.flag_list()) or '-'}\n  스트림 {len(doc.cfb.streams())}개: {', '.join(doc.cfb.streams()[:30])}")
                continue
            if a.prvtext:
                print(doc.prvtext())
                continue
            text = doc.text()
            if a.check:
                cov = coverage(doc.prvtext(), text)
                print(f"{'-' if cov is None else f'{cov:.3f}'}\t{len(text)}\t{doc.cell_addr_offset or '-'}\t{f}")
                continue
            if a.out_dir:
                dst = dest(f)
                with open(dst, "w", encoding="utf-8") as w:
                    w.write(text)
                print(f"OK\t{len(text)}\t{dst}")
            elif a.output:
                with open(a.output, "w", encoding="utf-8") as w:
                    w.write(text)
            else:
                sys.stdout.write(text)
            for n in doc.notes:
                print(f"  ※ {n}", file=sys.stderr)
        except Unsupported as e:
            rc = max(rc, 2)
            prv = doc.prvtext() if doc is not None and not a.info else ""
            if a.out_dir and prv.strip():  # 본문은 못 읽어도 미리보기 글자(앞부분)는 남김
                dst = dest(f)
                with open(dst, "w", encoding="utf-8") as w:
                    w.write(f"> [본문 못 읽음 — {e}] 아래는 한글이 저장 때 넣은 미리보기 글자(앞부분 일부)뿐이다.\n\n{prv}\n")
                print(f"부분\t{len(prv)}\t{dst}")
            print(f"못 읽음(지원 안 함)\t{e}\t{f}", file=sys.stderr)
        except Exception as e:  # 손상 파일 등
            rc = max(rc, 1)
            print(f"오류\t{type(e).__name__}: {e}\t{f}", file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
