# Research Deck Playbook

This is a practical companion to `research-ppt-builder/SKILL.md`. It gives
patterns for a **Chinese research report deck**, not a marketing deck.

## 1. Narrative is a chain, not a list

Every deck should be answerable as one chain:

```text
背景（已知什么）
  -> 动机（卡在哪里）
  -> 创新点（我们主张什么）
  -> 方法（怎么实现）
  -> 实验设计（怎么证明）
  -> 当前证据/风险（还差什么）
```

If a slide belongs to “背景”, it should not already make the method claim. If a
slide belongs to “动机”, it should name a concrete gap, contradiction, failure
mode, or missing evaluation — not just say “this is important”.

### Slide allocation (15–20 min)

| Section | Typical slides | One-line job |
| --- | --- | --- |
| 封面 / 目录 | 2 | Set scope and route |
| 背景 | 1–2 | What is known; assets and external evidence |
| 动机 | 1–2 | Why known methods are insufficient; why now |
| 创新点 | 1–2 | Claim + delta + falsifiable hypotheses |
| 方法 | 2–4 | Mechanism, architecture, training/inference contract |
| 实验设计 | 2–3 | H1–H4, baselines, ablations, metrics, Go/No-go |
| 当前状态 | 1 | Confirmed vs in progress vs planned |
| 风险 / 定位 | 1 | Reviewer attack and response |
| 结论 | 1 | Next action and success criterion |
| 附录 | 1–2 | Shapes, commands, extra tables |

## 2. Slide-level writing

### 2.1 The six fields

For each slide, write these before touching layout:

```text
title (claim)
核心结论 (one sentence)
说明 (2–4 explanatory bullets, full sentences)
视觉 (diagram / chart / cards / table / none)
证据 + 状态 (source + status)
讲稿 (3–6 sentences)
```

### 2.2 Good vs weak titles

| Weak (topic label) | Better (claim) |
| --- | --- |
| 背景 | AR VLA 已经有强动作头，但缺显式未来 |
| 动机 | 缺的不是预测器，是 future latent 与 AR 动作流的接口 |
| 方法 | teacher 离线生成 8 个 code，student 推理时不加载 teacher |
| 实验设计 | 先证明 future token 被因果使用，再谈成功率 |
| 结论 | 真实 cache 结果出来前，不把 5k 探针写成 H1 结论 |

### 2.3 “More explanation” without becoming a paper

A research report can carry more words than a pitch. Use this pattern:

- 1 claim sentence (title or lead).
- 2–4 explanatory bullets with `因为/所以/但` logic.
- 1 visual that anchors the claim.
- 1 evidence/status line.
- The fine print in speaker notes.

If a slide exceeds roughly 120 Chinese characters of body text, split it or move
the fine print to backup. If a slide has only keywords, add a sentence explaining
the causal link.

### 2.4 Background vs motivation

Background:

- field/task definition, input/output, benchmark;
- known method families and assets;
- external evidence (numbers, papers, code);
- what is already solved.

Motivation:

- a concrete gap, contradiction, missing interface, or failure mode;
- why naive approaches fail (not “they are weak”);
- why this asset/team can answer it;
- a falsifiable problem statement.

### 2.5 Innovation point

A strong slide answers four questions:

1. **Claim**: what changes if this works?
2. **Nearest prior art**: what are the 2–3 closest works, and what did they do?
3. **Delta**: what is different in mechanism/interface/training signal/evaluation?
4. **Falsifiability**: which experiment would prove us wrong?

Use a compact table:

| Prior work | What it does | Our delta |
| --- | --- | --- |
| ... | ... | ... |

### 2.6 Method

Use a **model/system architecture diagram** plus a **contract table**:

- Inputs/outputs and shapes.
- teacher vs student; training vs inference.
- what is frozen, what is trained, what is cached.
- what is new in the graph vs what is untouched.
- a legend for solid/dashed arrows.

If there are two stages (e.g., offline teacher, online student), draw them as
two lanes with a cache boundary, not as a single tangled graph.

### 2.7 Experiment design

Make the experiment plan executable. At minimum:

- H1–H4 (falsifiable hypotheses).
- Matched baseline(s), nearest-neighbor baseline(s), negative controls.
- Required ablations: random/shuffle, copy-current/constant, capacity/token-budget.
- Primary/secondary metrics; what is a meaningful effect.
- Data splits, seeds, training budget, evaluation protocol.
- Go/No-go and pivot condition.

A useful table:

| Hypothesis | Experiment | Metric | Kill condition |
| --- | --- | --- | --- |
| H1 | ... | ... | ... |

## 3. Visual grammar

### 3.1 Page skeleton

- 16:9; margins 0.5–0.7 in.
- Eyebrow label (section) at top-left; title 24–30 pt; a thin accent line.
- Content: 2–3 columns or a large diagram; footer with deck name + page number.
- Use one primary color, one accent, and neutral grays.
- Status colors: confirmed (green), in progress (orange), planned (gray).

### 3.2 Cards

Cards are for **parallel points**, not for paragraphs. Each card:

- header 2–5 words;
- body 1–3 short sentences;
- optional top accent line;
- same height/width in a row.

### 3.3 Architecture diagrams

- Use native shapes and arrows; do not flatten the whole diagram into a screenshot.
- Place `OFFLINE` and `ONLINE` lanes separately.
- Mark frozen/trained/cached with small tags.
- Label tensor shapes and the interface that crosses a boundary.
- Add a one-sentence takeaway under the diagram.
- Keep arrow directions consistent; add a legend for dashed lines.

### 3.4 Charts and tables

- Chart: title or slide title must state the comparison; label values; hide axes
  only if values are directly labeled.
- Table: keep ≤ 5 columns; use a header row; keep one idea per row.
- Do not use 3D charts or competing color palettes.
- Put source/status under the chart in 9–11 pt.

## 4. Python-PPTX implementation notes

`python-pptx` is not required by the skill's validator, but it is a common way to
build editable slides. Check availability first:

```bash
python3 -c "import pptx; print(pptx.__version__)"
```

If available:

- Start from a blank layout; set slide size to 13.333 × 7.5 in.
- Use `add_textbox`, `add_shape`, `add_connector`, `add_chart`, `add_table`.
- Put all diagrams in rounded rectangles with explicit coordinates; keep
  dimensions in variables so layout changes are easy.
- Set font name/color/size per run, including East Asian font (`a:ea`) if needed.
- Avoid relying on auto-fit; it often fails for CJK and mixed-language text.
- Add notes with `slide.notes_slide.notes_text_frame.text`.
- Save `.pptx`; if `soffice` is available, convert to PDF and inspect every page.

A minimal geometry pattern:

```python
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor

prs = Presentation()
prs.slide_width = Inches(13.333)
prs.slide_height = Inches(7.5)
slide = prs.slides.add_slide(prs.slide_layouts[6])
box = slide.shapes.add_textbox(Inches(0.6), Inches(0.5), Inches(8), Inches(0.6))
run = box.text_frame.paragraphs[0].add_run()
run.text = "标题：写结论，不写栏目名"
run.font.size = Pt(26)
run.font.bold = True
run.font.color.rgb = RGBColor(0x18, 0x28, 0x40)
prs.save("deck.pptx")
```

For charts, prefer `CategoryChartData` + `XL_CHART_TYPE.COLUMN_CLUSTERED` for a
small comparison; hide the value axis only when data labels are shown.

## 5. QA that actually catches problems

1. Convert to PDF (`soffice --headless --convert-to pdf ...`) and render every
   page to PNG (e.g., with PyMuPDF or another PDF renderer).
2. Inspect all pages for overlap/clipping, especially:
   - long English model names in Chinese text;
   - metric cards and chart labels;
   - diagrams with dashed arrows and legends;
   - tables with wrapped cells.
3. Reopen the `.pptx` with the library to check:
   - slide count and page numbers;
   - every slide has notes;
   - no empty text frames or placeholders;
   - shapes are inside the slide bounds (except intentional decoration).
4. Check content:
   - every numeric claim matches the evidence ledger;
   - synthetic/real/in-progress states are not mixed;
   - the five required sections appear in order and each has content.

## 6. Evidence status vocabulary

Use a small, consistent set:

- `已确认`: reproduced or directly verified.
- `工程验证`: pipeline/protocol works; not yet a full scientific result.
- `进行中`: actively running; numbers may change.
- `计划中`: not started; do not present as a result.
- `负对照`: a deliberate negative control or synthetic baseline.
- `外部证据`: cited paper/benchmark, not our experiment.
- `未验证`: hypothesis not yet tested.

The status should be visible on the slide when it affects interpretation; it can
be a small tag in the footer or evidence line.
