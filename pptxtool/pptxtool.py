#!/usr/bin/env python3
"""pptxtool — pptx 읽기·채우기·(뼈대)만들기. 설치 없이 파이썬 표준 라이브러리만 쓴다.

읽기:   presentation.xml의 슬라이드 순서대로 글상자·표 글자를 뽑는다(그림·SmartArt·차트 속 글자, 발표자 메모는 안 읽음).
채우기: 슬라이드 글자 속 {{이름}} 자리표시를 값으로 바꾼다(같은 글자 묶음(run) 안에 있을 때). 못 찾으면 저장하지 않는다.
만들기: Office 테마 파일(.thmx — 마스터·레이아웃·테마)을 뼈대로 쓰고 슬라이드 XML만 새로 쓴다(python-pptx가 기본 틀을 쓰는 방식과 같음).
        python-pptx를 쓸 수 있으면 그쪽이 낫다(그림·차트·레이아웃). 이 build는 설치가 안 되는 곳(채팅 샌드박스 등)에서 쓰는 뼈대다.
        테마 파일: --theme 경로 > 환경변수 PPTX_THEME > macOS PowerPoint 설치본 기본 테마(있으면).

쓰는 법:
  python3 pptxtool.py read  <입력.pptx> [--counts]                 # --counts: 글자는 안 보이고 개수만
  python3 pptxtool.py fill  <입력.pptx> <출력.pptx> 이름=값 [이름=값 …]
  python3 pptxtool.py build <출력.pptx> [--theme 테마.thmx]          # 시험용 3장(제목·목록·병합 표)
  다른 스크립트에서: import pptxtool; pptxtool.build(경로, slides=[(레이아웃 번호, pptxtool.slide_xml([...])), …], theme=…)
작성·수정: 2026-10-06 (처음 공개본) · 2026-11-16 (빈 글상자·빈 표 셀에 빈 문단 하나 — PowerPoint 복구 경고 막음)
"""
import os
import posixpath
import re
import sys
import zipfile
from datetime import datetime, timezone
from xml.sax.saxutils import escape
import xml.etree.ElementTree as ET

MAC_THMX = "/Applications/Microsoft PowerPoint.app/Contents/Resources/Office Themes/Office 2013 - 2022 Theme.thmx"
THMX = os.environ.get("PPTX_THEME") or MAC_THMX
NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}
A, P, R = NS["a"], NS["p"], NS["r"]
RT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
CT_P = "application/vnd.openxmlformats-officedocument.presentationml"
XMLDECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
NSDECL = f'xmlns:a="{A}" xmlns:r="{R}" xmlns:p="{P}"'


# ---------------------------------------------------------------- 만들기
FONT = "맑은 고딕"  # None이면 테마 글꼴(+mn-ea)에 맡김 — Quick Look 등 다른 뷰어는 테마의 한글(Hang) 대응을 안 읽어 명조로 대체됨(시험 확인)


def run(text, sz=None, b=False):
    attrs = ' lang="ko-KR" altLang="en-US"' + (f' sz="{sz}"' if sz else "") + (' b="1"' if b else "")
    font = f'<a:latin typeface="{FONT}"/><a:ea typeface="{FONT}"/>' if FONT else ""
    return f'<a:r><a:rPr{attrs} dirty="0">{font}</a:rPr><a:t>{escape(text)}</a:t></a:r>'


def para(text, lvl=0, **kw):
    ppr = f'<a:pPr lvl="{lvl}"/>' if lvl else ""
    return f"<a:p>{ppr}{run(text, **kw)}</a:p>"


def paras_xml(paras):
    """txBody 안 문단 XML. 문단이 없으면 빈 문단 하나(<a:p/>) — txBody에 a:p가 하나도 없으면 스키마 위반이라 PowerPoint가 복구 경고를 낸다."""
    return "".join(paras) or "<a:p/>"


def placeholder(sid, name, ph, paras):
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{sid}" name="{escape(name)}"/><p:cNvSpPr><a:spLocks noGrp="1"/></p:cNvSpPr>'
            f'<p:nvPr>{ph}</p:nvPr></p:nvSpPr><p:spPr/>'
            f'<p:txBody><a:bodyPr/><a:lstStyle/>{paras_xml(paras)}</p:txBody></p:sp>')


def cell(text, span=None, hmerge=False, header=False):
    line = ''.join(f'<a:{e} w="12700"><a:solidFill><a:srgbClr val="000000"/></a:solidFill></a:{e}>' for e in ("lnL", "lnR", "lnT", "lnB"))
    fill = '<a:solidFill><a:srgbClr val="E6E6E6"/></a:solidFill>' if header else '<a:noFill/>'
    attr = (f' gridSpan="{span}"' if span else "") + (' hMerge="1"' if hmerge else "")
    body = paras_xml([] if hmerge or not text else [para(text, sz=1600, b=header)])  # 빈 칸(""·None)·병합으로 가려진 칸 = 빈 문단 하나
    return f'<a:tc{attr}><a:txBody><a:bodyPr/><a:lstStyle/>{body}</a:txBody><a:tcPr>{line}{fill}</a:tcPr></a:tc>'


def table_frame(sid, rows_xml, widths, x=838200, y=1825625, row_h=457200):
    grid = "".join(f'<a:gridCol w="{w}"/>' for w in widths)
    trs = "".join(f'<a:tr h="{row_h}">{r}</a:tr>' for r in rows_xml)
    return (f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{sid}" name="표 1"/>'
            f'<p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/></p:nvGraphicFramePr>'
            f'<p:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{sum(widths)}" cy="{row_h * len(rows_xml)}"/></p:xfrm>'
            f'<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
            f'<a:tbl><a:tblPr firstRow="1"/><a:tblGrid>{grid}</a:tblGrid>{trs}</a:tbl></a:graphicData></a:graphic></p:graphicFrame>')


def slide_xml(shapes):
    return (XMLDECL + f'<p:sld {NSDECL}><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>'
            '<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>'
            + "".join(shapes) + '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>')


def demo_slides():
    """(레이아웃 번호, 슬라이드 XML) 목록 — 시험용 3장."""
    s1 = slide_xml([
        placeholder(2, "제목 1", '<p:ph type="ctrTitle"/>', [para("pptxtool 시험 슬라이드")]),
        placeholder(3, "부제목 2", '<p:ph type="subTitle" idx="1"/>', [para("표준 라이브러리로 만든 pptx"), para("작성일 {{작성일}}")]),
    ])
    s2 = slide_xml([
        placeholder(2, "제목 1", '<p:ph type="title"/>', [para("1. 목록")]),
        placeholder(3, "내용 2", '<p:ph idx="1"/>', [para("첫째 항목"), para("둘째 항목 — 한글·English·123"), para("들여 쓴 하위 항목", lvl=1)]),
    ])
    rows = [
        cell("항목", header=True) + cell("금액(원)", header=True) + cell("비고", header=True),
        cell("항목 A") + cell("1,000,000") + cell("예시"),
        cell("항목 B") + cell("2,000,000") + cell("예시"),
        cell("합계(병합 칸)", span=2) + cell("", hmerge=True) + cell("3,000,000"),
    ]
    s3 = slide_xml([
        placeholder(2, "제목 1", '<p:ph type="title"/>', [para("2. 표(병합 칸 포함)")]),
        table_frame(4, rows, [4000000, 3000000, 3000000]),
    ])
    return [(1, s1), (2, s2), (6, s3)]


MEDIA_CT = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "bmp": "image/bmp", "tif": "image/tiff",
            "tiff": "image/tiff", "emf": "image/x-emf", "wmf": "image/x-wmf", "svg": "image/svg+xml",
            "wdp": "image/vnd.ms-photo", "jxr": "image/vnd.ms-photo"}


def theme_parts(src):
    """테마 파일에서 옮길 부분 목록. 지원하지 않는 테마면 이유를 들어 멈춘다(깨진 pptx를 만들지 않으려고).
    지원: 마스터 1개, presentation.xml이 rId1(마스터)만 가리킴, 옮기는 부분의 관계 대상이 모두 옮기는 부분 안에 있음."""
    names = src.namelist()
    masters = [n for n in names if re.fullmatch(r"theme/slideMasters/slideMaster\d+\.xml", n)]
    if masters != ["theme/slideMasters/slideMaster1.xml"]:
        raise SystemExit(f"마스터가 1개인 테마만 지원한다: {masters}")
    pres_ids = set(re.findall(r'r:id="([^"]+)"', src.read("theme/presentation.xml").decode("utf-8")))
    if pres_ids != {"rId1"}:
        raise SystemExit(f"presentation.xml이 마스터(rId1) 말고 다른 부분도 가리킨다: {sorted(pres_ids)}")
    parts = [n for n in names if n.startswith(("theme/slideMasters/", "theme/slideLayouts/", "theme/media/"))
             or n in ("theme/theme/theme1.xml", "theme/theme/_rels/theme1.xml.rels")]
    have, missing = set(parts), []
    for n in parts:
        if not n.endswith(".rels"):
            continue
        base = posixpath.dirname(posixpath.dirname(n))  # theme/slideMasters/_rels/x.xml.rels → theme/slideMasters
        for r in ET.fromstring(src.read(n)):
            if r.get("TargetMode") == "External":
                continue
            if posixpath.normpath(posixpath.join(base, r.get("Target", ""))) not in have:
                missing.append(f"{n} → {r.get('Target')}")
    if missing:
        raise SystemExit("테마 안에서 찾지 못한 부분이 있어 멈춤(이 테마는 python-pptx로): " + "; ".join(missing[:5]))
    return parts


def build(out_path, slides=None, theme=None, title="", creator="pptxtool"):
    slides = slides or demo_slides()
    theme = theme or THMX
    if not os.path.isfile(theme):
        raise SystemExit(f"테마 파일(.thmx)이 없음: {theme} — --theme 또는 환경변수 PPTX_THEME로 지정")
    src = zipfile.ZipFile(theme)
    names = src.namelist()
    layouts = sorted(n for n in names if re.fullmatch(r"theme/slideLayouts/slideLayout\d+\.xml", n))
    parts = theme_parts(src)
    bad = sorted({no for no, _ in slides if f"theme/slideLayouts/slideLayout{no}.xml" not in names})
    if bad:
        raise SystemExit(f"테마에 없는 레이아웃 번호: {bad} (이 테마의 레이아웃 1~{len(layouts)})")
    media_ext = sorted({n.rsplit(".", 1)[-1].lower() for n in parts if n.startswith("theme/media/") and "." in n} - {"jpeg"})
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        # 1) 테마 파일의 마스터·레이아웃·테마(·그림)를 ppt/ 아래로 옮김(상대 경로 rels는 그대로 맞음)
        for n in parts:
            z.writestr("ppt/" + n[len("theme/"):], src.read(n))
        # 2) presentation.xml — 테마 파일 것에 슬라이드 목록(sldIdLst)만 끼움(순서: sldMasterIdLst 다음)
        pres = src.read("theme/presentation.xml").decode("utf-8")
        ids = "".join(f'<p:sldId id="{256 + i}" r:id="rIdS{i + 1}"/>' for i in range(len(slides)))
        pres = re.sub(r"(</p:sldMasterIdLst>)", r"\1<p:sldIdLst>" + ids + "</p:sldIdLst>", pres, count=1)
        z.writestr("ppt/presentation.xml", pres)
        rels = [f'<Relationship Id="rId1" Type="{RT}/slideMaster" Target="slideMasters/slideMaster1.xml"/>',
                f'<Relationship Id="rId2" Type="{RT}/theme" Target="theme/theme1.xml"/>',
                f'<Relationship Id="rId3" Type="{RT}/presProps" Target="presProps.xml"/>',
                f'<Relationship Id="rId4" Type="{RT}/viewProps" Target="viewProps.xml"/>',
                f'<Relationship Id="rId5" Type="{RT}/tableStyles" Target="tableStyles.xml"/>']
        rels += [f'<Relationship Id="rIdS{i + 1}" Type="{RT}/slide" Target="slides/slide{i + 1}.xml"/>' for i in range(len(slides))]
        z.writestr("ppt/_rels/presentation.xml.rels", XMLDECL + f'<Relationships xmlns="{NS["rel"]}">' + "".join(rels) + "</Relationships>")
        z.writestr("ppt/presProps.xml", XMLDECL + f"<p:presentationPr {NSDECL}/>")
        z.writestr("ppt/viewProps.xml", XMLDECL + f"<p:viewPr {NSDECL}/>")
        z.writestr("ppt/tableStyles.xml", XMLDECL + f'<a:tblStyleLst xmlns:a="{A}" def="{{5C22544A-7EE6-4342-B048-85BDC9FD1C3A}}"/>')
        # 3) 슬라이드
        for i, (layout_no, xml) in enumerate(slides, 1):
            z.writestr(f"ppt/slides/slide{i}.xml", xml)
            z.writestr(f"ppt/slides/_rels/slide{i}.xml.rels", XMLDECL + f'<Relationships xmlns="{NS["rel"]}"><Relationship Id="rId1" Type="{RT}/slideLayout" Target="../slideLayouts/slideLayout{layout_no}.xml"/></Relationships>')
        # 4) 문서 속성·패키지 목록
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        z.writestr("docProps/core.xml", XMLDECL + '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                    f'<dc:title>{escape(title)}</dc:title><dc:creator>{escape(creator)}</dc:creator><dcterms:created xsi:type="dcterms:W3CDTF">{now}</dcterms:created><dcterms:modified xsi:type="dcterms:W3CDTF">{now}</dcterms:modified></cp:coreProperties>')
        z.writestr("docProps/app.xml", XMLDECL + f'<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties"><Slides>{len(slides)}</Slides></Properties>')
        z.writestr("_rels/.rels", XMLDECL + f'<Relationships xmlns="{NS["rel"]}">'
                   f'<Relationship Id="rId1" Type="{RT}/officeDocument" Target="ppt/presentation.xml"/>'
                   '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
                   f'<Relationship Id="rId3" Type="{RT}/extended-properties" Target="docProps/app.xml"/></Relationships>')
        ov = [("/ppt/presentation.xml", f"{CT_P}.presentation.main+xml"),
              ("/ppt/slideMasters/slideMaster1.xml", f"{CT_P}.slideMaster+xml"),
              ("/ppt/theme/theme1.xml", "application/vnd.openxmlformats-officedocument.theme+xml"),
              ("/ppt/presProps.xml", f"{CT_P}.presProps+xml"),
              ("/ppt/viewProps.xml", f"{CT_P}.viewProps+xml"),
              ("/ppt/tableStyles.xml", f"{CT_P}.tableStyles+xml"),
              ("/docProps/core.xml", "application/vnd.openxmlformats-package.core-properties+xml"),
              ("/docProps/app.xml", "application/vnd.openxmlformats-officedocument.extended-properties+xml")]
        ov += [("/ppt/" + n[len("theme/"):], f"{CT_P}.slideLayout+xml") for n in layouts]
        ov += [(f"/ppt/slides/slide{i}.xml", f"{CT_P}.slide+xml") for i in range(1, len(slides) + 1)]
        ct = (XMLDECL + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
              '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
              '<Default Extension="xml" ContentType="application/xml"/><Default Extension="jpeg" ContentType="image/jpeg"/>'
              + "".join(f'<Default Extension="{e}" ContentType="{MEDIA_CT.get(e, "application/octet-stream")}"/>' for e in media_ext)
              + "".join(f'<Override PartName="{p}" ContentType="{t}"/>' for p, t in ov) + "</Types>")
        z.writestr("[Content_Types].xml", ct)
    return out_path


# ---------------------------------------------------------------- 채우기
def same_file(a, b):
    """같은 파일인가 — 경로 글자 비교에 더해 실제 파일(장치·i-node)로도 본다(대소문자를 안 가리는 디스크 대비)."""
    return os.path.realpath(a) == os.path.realpath(b) or (os.path.exists(a) and os.path.exists(b) and os.path.samefile(a, b))


def fill(in_path, out_path, mapping):
    """슬라이드 XML의 {{이름}}을 값으로 바꾼다. 이름마다 바꾼 개수를 돌려준다.
    못 찾은 이름이 하나라도 있으면 저장하지 않고 멈춘다(hwpxtool fill과 같은 규칙)."""
    if same_file(in_path, out_path):
        raise SystemExit("결과 파일이 입력(원본)과 같은 파일 — 원본은 덮어쓰지 않는다")
    hits = {k: 0 for k in mapping}
    ONE = re.compile(r"\{\{(" + "|".join(re.escape(k) for k in sorted(mapping, key=len, reverse=True)) + r")\}\}")  # 한 번에 — 값 속 {{…}}는 다시 안 바꿈
    tmp = out_path + ".tmp_fill"
    with zipfile.ZipFile(in_path) as src, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            data = src.read(info.filename)
            if re.fullmatch(r"ppt/slides/slide\d+\.xml", info.filename):
                text = data.decode("utf-8")
                def one(m):
                    hits[m.group(1)] += 1
                    return escape(mapping[m.group(1)])
                text = ONE.sub(one, text)
                data = text.encode("utf-8")
            dst.writestr(info, data)
    missing = [k for k, c in hits.items() if c == 0]
    if missing:
        os.remove(tmp)
        raise SystemExit(f"못 찾은 자리표시(저장 안 함): {missing}")
    os.replace(tmp, out_path)
    return hits


# ---------------------------------------------------------------- 읽기
def slide_order(z):
    pres = ET.fromstring(z.read("ppt/presentation.xml"))
    rels = ET.fromstring(z.read("ppt/_rels/presentation.xml.rels"))
    target = {r.get("Id"): r.get("Target") for r in rels}
    out = []
    for sid in pres.iterfind(".//p:sldIdLst/p:sldId", NS):
        t = target[sid.get(f"{{{R}}}id")]
        out.append("ppt/" + t.lstrip("/").removeprefix("ppt/"))
    return out


def para_text(p):
    return "".join(t.text or "" for t in p.iter(f"{{{A}}}t"))


def read(path):
    """[(슬라이드 번호, [줄…])] — 표는 '칸 | 칸' 한 줄로."""
    result = []
    with zipfile.ZipFile(path) as z:
        for no, part in enumerate(slide_order(z), 1):
            root = ET.fromstring(z.read(part))
            lines = []
            for el in root.iter():
                if el.tag == f"{{{P}}}sp":
                    for p in el.iterfind(".//a:p", NS):
                        s = para_text(p)
                        if s:
                            lines.append(s)
                elif el.tag == f"{{{A}}}tbl":
                    for tr in el.iterfind("a:tr", NS):
                        cells = [" ".join(filter(None, (para_text(p) for p in tc.iterfind(".//a:p", NS)))) for tc in tr.iterfind("a:tc", NS) if tc.get("hMerge") != "1" and tc.get("vMerge") != "1"]
                        lines.append(" | ".join(cells))
            result.append((no, lines))
    return result


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "build":
        rest = sys.argv[2:]
        th = None
        if "--theme" in rest:
            i = rest.index("--theme")
            if i + 1 >= len(rest):
                sys.exit("--theme 뒤에 테마 파일(.thmx) 경로가 필요하다")
            th = rest[i + 1]
            del rest[i:i + 2]
        if len(rest) != 1:
            sys.exit("쓰는 법: pptxtool.py build <출력.pptx> [--theme 테마.thmx]")
        print(build(rest[0], theme=th))
    elif cmd == "fill":
        if len(sys.argv) < 5:
            sys.exit("쓰는 법: pptxtool.py fill <입력.pptx> <출력.pptx> 이름=값 [이름=값 …]")
        if any("=" not in a or a.startswith("=") for a in sys.argv[4:]):
            sys.exit("채울 값은 '이름=값' 모양이어야 한다")
        m = dict(a.split("=", 1) for a in sys.argv[4:])
        print(fill(sys.argv[2], sys.argv[3], m))
    elif cmd == "read":
        path = next((x for x in sys.argv[2:] if not x.startswith("--")), None)
        if path is None:
            sys.exit("쓰는 법: pptxtool.py read <입력.pptx> [--counts]")
        res = read(path)
        if "--counts" in sys.argv:
            print(f"슬라이드 {len(res)}장, 줄 {sum(len(l) for _, l in res)}개, 글자 {sum(len(s) for _, l in res for s in l)}자")
        else:
            for no, lines in res:
                print(f"[슬라이드 {no}]")
                for s in lines:
                    print("  " + s)
    else:
        print(__doc__)
        sys.exit(1)
