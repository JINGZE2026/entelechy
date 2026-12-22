# Document Processing Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Reading PDF files (PDF, 文档, document)
- Reading Word/DOCX files (Word, DOCX, 文档)
- Reading text files (TXT, MD, 文本)
- Extracting text from documents (提取, extract, text extraction)
- Summarizing document content (总结, summarize, abstract)
- Searching within documents (搜索, search within document)
- Comparing multiple documents (对比, compare documents)
- Converting document formats (转换, convert format)

**Keywords (Chinese):** PDF, Word, 文档, 文件, 提取, 总结, 摘要, 内容, 阅读, 查看, 转换
**Keywords (English):** PDF, Word, DOCX, document, file, extract, summarize, abstract, content, read, view, convert

## Level 2 — Execution Steps

### Step 1: Document Discovery
1. Identify file path(s)
2. Verify file existence
3. Detect file format from extension or content
4. Check file size (warn if very large)

### Step 2: Format-Specific Loading
Choose appropriate tool based on format:
- **PDF:** Use `file_processor` with PDF extraction
- **DOCX:** Use `file_processor` with Word extraction
- **TXT/MD:** Direct file reading
- **Images with text:** Use OCR capabilities if available

### Step 3: Content Extraction
1. Extract text content from document
2. Preserve structure (headings, paragraphs, lists) if possible
3. Extract metadata (title, author, date, page count)
4. Handle tables, images, and special formatting

### Step 4: Analysis (if requested)
Based on user request:
- **Summary:** Generate concise summary of key points
- **Search:** Find specific keywords or sections
- **Comparison:** Compare content across multiple documents
- **Translation:** Translate content if needed
- **Q&A:** Answer questions based on document content

### Step 5: Output Formatting
Present extracted content in clean, readable format:
- Preserve document structure with markdown
- Highlight key sections
- Include page/section references
- Note any extraction limitations

## Level 3 — Examples & Edge Cases

### Example 1: PDF Summary
**User:** "总结一下这个PDF的内容"
**Execution:**
1. Read PDF file
2. Extract text content
3. Identify main sections and key points
4. Generate structured summary

### Example 2: Document Search
**User:** "在合同里找到付款条款"
**Execution:**
1. Read document
2. Search for keywords (付款, payment, 金额, amount)
3. Extract relevant sections
4. Present with context

### Example 3: Multiple Document Comparison
**User:** "对比这两份报告的差异"
**Execution:**
1. Read both documents
2. Extract key sections
3. Compare structure and content
4. Highlight differences and similarities

### Edge Case 1: Scanned PDF (Image-based)
**Handling:**
- Detect if PDF contains only images
- Note that text extraction may be limited
- Suggest OCR if available
- Provide what can be extracted

### Edge Case 2: Corrupted or Password-Protected File
**Handling:**
- Detect protection/corruption
- Inform user of limitation
- Suggest providing password or alternative file

### Edge Case 3: Very Large Document
**Handling:**
- Extract in chunks or by sections
- Focus on table of contents first
- Allow user to specify pages of interest
- Note memory constraints

### Edge Case 4: Complex Formatting
**Handling:**
- Note formatting that couldn't be preserved
- Extract text in reading order
- Preserve tables as markdown tables when possible
- Note images/charts that were skipped

### Edge Case 5: Non-Text Content
**Handling:**
- For presentations: extract slide text and notes
- For spreadsheets: extract cell data and formulas
- For images: describe or note inability to process

## Tools Used
- `file_processor` — Extract text from PDF/DOCX
- `file_read` / `read_file` — Read text-based documents
- `text_processing` — Text analysis and summarization
- `code_execute` — Advanced processing with Python libraries

## Output Format
```
## 文档处理报告

### 文档信息
- 文件名: [filename]
- 格式: [format]
- 页数/大小: [pages/size]
- 提取时间: [timestamp]

### 内容摘要
[Concise summary of document content]

### 关键内容
#### [Section 1]
[Extracted content with context]

#### [Section 2]
...

### 元数据
- 标题: [title]
- 作者: [author]
- 创建日期: [date]

### 备注
[Extraction limitations, missing content, etc.]
```
