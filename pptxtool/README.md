# pptxtool

PowerPoint `.pptx`를 **읽고**, 슬라이드 속 `{{이름}}` 자리표시를 **채우고**, Office 테마로 뼈대 슬라이드를 **만듭니다**.
**설치가 필요 없습니다** — 파이썬 3.9 이상 표준 라이브러리만 씁니다.

> 그림·차트·세밀한 배치까지 만들려면 `python-pptx`(`pip install python-pptx`)가 낫습니다.
> 이 도구는 설치가 안 되는 곳(채팅 샌드박스 등)에서 읽기·채우기를 하고, 간단한 뼈대를 만드는 용도입니다.

## 사용법

```bash
python3 pptxtool.py read  발표.pptx              # 슬라이드 순서대로 글상자·표 글자
python3 pptxtool.py read  발표.pptx --counts     # 글자는 보이지 않고 장·줄·글자 수만
python3 pptxtool.py fill  틀.pptx 결과.pptx 기관명=○○기관 작성일=2026-10-06
python3 pptxtool.py build 시험.pptx --theme "Office Theme.thmx"   # 시험용 3장(제목·목록·병합 표)
```

다른 스크립트에서 슬라이드를 직접 짜서 만들 때:

```python
import pptxtool as P
s1 = P.slide_xml([P.placeholder(2, "제목 1", '<p:ph type="ctrTitle"/>', [P.para("제목")])])
P.build("결과.pptx", slides=[(1, s1)], theme="테마.thmx", title="제목", creator="작성자")
```

## 읽기

`ppt/presentation.xml`의 슬라이드 순서대로 글상자 문단과 표(한 줄 = 칸을 ` | `로 이음, 병합으로 가려진 칸은 뺌)를 뽑습니다.
그림·SmartArt·차트 속 글자와 발표자 메모는 읽지 않습니다.

## 채우기

슬라이드 XML의 `{{이름}}`을 값으로 바꿉니다. 자리표시가 한 글자 묶음(run) 안에 있어야 합니다 — PowerPoint에서 한 번에 입력하면 대개 그렇습니다.
**하나라도 못 찾으면 저장하지 않고 멈춥니다.** 결과 파일이 입력과 같은 파일이면(대소문자만 다른 이름 포함) 멈춥니다. 값의 `&`·`<`는 XML에 맞게 바꿔 넣습니다.
자리표시는 한 번에 바꿉니다 — 값 안에 `{{…}}`가 있어도 다시 바꾸지 않습니다.

## 만들기(`build`)

Office 테마 파일(`.thmx` — 마스터·레이아웃·테마)을 뼈대로 쓰고 슬라이드 XML만 새로 씁니다(python-pptx가 기본 틀을 쓰는 방식과 같음).
한글이 다른 뷰어에서 명조로 바뀌지 않도록 글자에 동아시아 글꼴(기본 맑은 고딕)을 직접 넣습니다.

테마 파일 찾는 순서: `--theme` 경로 → 환경변수 `PPTX_THEME` → macOS PowerPoint 설치본 기본 테마
(`/Applications/Microsoft PowerPoint.app/Contents/Resources/Office Themes/Office 2013 - 2022 Theme.thmx`, 있으면).

- 테마 안 그림(`theme/media/`)과 테마 관계 파일도 함께 옮깁니다.
- 다음 테마는 깨진 파일을 만들지 않도록 **멈춥니다**: 마스터가 2개 이상, `presentation.xml`이 마스터 말고 다른 부분을 가리킴, 옮길 부분이 가리키는 파일이 테마 안에 없음. 슬라이드의 레이아웃 번호가 테마에 없을 때도 멈춥니다.
- `.potx`·`.pptx` 틀은 테마 파일이 아니므로 `build`에 쓰지 않습니다 — 그런 틀은 `fill`로 채웁니다.
- 빈 글상자(`placeholder(…, [])`)와 빈 표 셀(`cell("")`)에는 빈 문단 하나(`<a:p/>`)를 넣습니다 — 문단이 없는 글상자는 PowerPoint가 복구 경고를 냅니다. 글상자를 직접 짤 때는 `paras_xml(문단 목록)`을 쓰면 같습니다.

## 시험

PowerPoint 설치본 테마 39개로 모두 만들어 보았고(2026-10-06), 모든 결과가 패키지 무결성 점검(관계 대상·콘텐츠 형식)과 python-pptx 열기를 통과했습니다.
macOS 미리보기(Quick Look)로 그려 보았습니다. 실제 PowerPoint로 열어 보는 시험은 하지 않았습니다.

---
작성·수정: 2026-10-06 (처음 공개본)
작성·수정: 2026-11-16 (빈 글상자·빈 표 셀 — 빈 문단 하나)
