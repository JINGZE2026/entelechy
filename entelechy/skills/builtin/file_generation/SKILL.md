# File Generation Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Generating PowerPoint presentations (PPT, 演示文稿, 幻灯片, presentation)
- Creating PDF documents (PDF, 生成PDF, pdf报告)
- Creating charts or visualizations (图表, chart, plot, 可视化, 柱状图, 折线图, 饼图)
- Generating Markdown documents (Markdown, .md, 文档)
- Exporting analysis results as files (导出, export, 生成文件)
- Creating reports with mixed content (报告, report, 综合报告)
- Batch generating multiple output formats (批量生成, multi-format)

**Keywords (Chinese):** PPT, PDF, 图表, 生成, 导出, 报告, 演示, 可视化, Markdown, 幻灯片
**Keywords (English):** PPT, PDF, chart, generate, export, report, presentation, visualize, Markdown, slide, plot

## Level 2 — Execution Steps

### Step 1: Format Detection
Determine output format from user request:
- PPT/PPTX: presentation, slides, 演示
- PDF: document, report-pdf, pdf
- Chart: plot, chart, 可视化 (choose ChartType: BAR/LINE/PIE/SCATTER/AREA/HISTOGRAM/HEATMAP/RADAR/TREEMAP/BOX)
- Markdown: .md, markdown, 文档

### Step 2: Check Capabilities
1. `caps = file_generator.capabilities` - check available formats
2. If requested format not in caps, inform user and suggest fallback:
   - PPTX not available -> Markdown fallback
   - PDF not available -> Markdown fallback
   - Plotly not available -> Matplotlib fallback -> SVG fallback

### Step 3: Generate PPT
1. Build PPTSpec:
   ```python
   spec = PPTSpec(
       title="...",
       author="Entelechy",
       slides=[
           SlideContent(title="...", body="...", bullets=[...], chart_config=...),
           ...
       ],
       template="default",
       aspect_ratio="16:9"
   )
   ```
2. `result = await file_generator.generate_ppt(spec)`
3. Returns GeneratedFile: path, format, name, size_bytes

### Step 4: Generate Chart
1. Build ChartSpec:
   ```python
   spec = ChartSpec(
       chart_type=ChartType.BAR,
       data={"categories": [...], "values": [...]},
       title="...",
       x_label="...", y_label="..."
   )
   ```
2. `result = await file_generator.generate_chart(spec)`

### Step 5: Generate PDF
1. Build PDFSpec:
   ```python
   spec = PDFSpec(
       title="...",
       content="...",  # Markdown or plain text
       author="Entelechy",
       toc=True,
       page_size="A4"
   )
   ```
2. `result = await file_generator.generate_pdf(spec)`

### Step 6: Generate Markdown
1. `result = await file_generator.generate_markdown(title, content, metadata)`

## Level 3 — Examples & Edge Cases

### Example 1: Business Presentation
**User:** "帮我做一个季度销售汇报PPT"
**Execution:**
1. Collect data (from conversation or user files)
2. Build PPTSpec with title slide + data slides + chart slides
3. generate_ppt(spec) -> GeneratedFile

### Example 2: Data Visualization
**User:** "画一个柱状图对比各省份GDP"
**Execution:**
1. Prepare data dict with categories and values
2. Build ChartSpec(chart_type=BAR, data=..., title="各省份GDP对比")
3. generate_chart(spec) -> GeneratedFile

### Example 3: Multi-format Report
**User:** "生成一份研究报告，同时要PDF和PPT"
**Execution:**
1. Generate Markdown content first
2. generate_pdf(PDFSpec(...)) for PDF version
3. generate_ppt(PPTSpec(...)) for PPT summary

### Edge Case 1: python-pptx Not Installed
**Handling:** Fallback to Markdown format, inform user: "PPT generation requires python-pptx. Generated Markdown instead. Install: pip install python-pptx"

### Edge Case 2: No Data Provided
**Handling:** Ask user for data source, or generate template with placeholder data

### Edge Case 3: Very Large Dataset for Chart
**Handling:** Sample or aggregate data, suggest interactive Plotly for large datasets

### Edge Case 4: Unicode/CJK Content
**Handling:** Ensure font supports CJK characters, use system fonts as fallback

## Tools Used
- `file_generator.generate_ppt(spec)` - PowerPoint generation
- `file_generator.generate_pdf(spec)` - PDF generation
- `file_generator.generate_chart(spec)` - Chart/visualization generation
- `file_generator.generate_markdown(title, content, metadata)` - Markdown generation
- `file_generator.capabilities` - Check available formats
- `file_generator.list_generated()` - List previously generated files
