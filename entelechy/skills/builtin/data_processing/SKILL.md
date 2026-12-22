# Data Processing Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Reading or analyzing CSV/JSON/Excel files (数据, data, CSV, JSON, Excel)
- Statistical analysis or summaries (统计, statistics, summarize, analyze)
- Data transformation or cleaning (清洗, clean, transform, convert)
- Filtering or querying data (筛选, filter, query, search)
- Data visualization suggestions (可视化, visualize, chart, plot)
- Generating reports from data (报告, report, generate)
- Comparing datasets (对比, compare datasets)
- Aggregating or grouping data (聚合, aggregate, group)

**Keywords (Chinese):** 数据, CSV, JSON, Excel, 表格, 统计, 分析, 清洗, 筛选, 过滤, 聚合, 分组, 可视化, 图表, 报告
**Keywords (English):** data, CSV, JSON, Excel, table, statistics, analyze, clean, transform, filter, query, aggregate, group, visualize, chart, plot, report

## Level 2 — Execution Steps

### Step 1: Data Discovery
1. Identify file path or data source
2. Check file existence and size
3. Detect file format (CSV, JSON, Excel, etc.)
4. Estimate data volume (rows, columns, memory requirements)

### Step 2: Data Loading & Inspection
1. Read first few rows to understand structure
2. Detect column types (numeric, text, date, categorical)
3. Check for missing values, duplicates, anomalies
4. Get basic statistics (count, mean, min, max for numeric columns)

### Step 3: Analysis Strategy
Based on user request, determine analysis type:
- **Descriptive:** Summary statistics, distributions
- **Diagnostic:** Correlation, anomaly detection, root cause
- **Comparative:** Group-by, pivot, cross-tabulation
- **Transformative:** Cleaning, normalization, feature engineering

### Step 4: Execution
1. Use `code_execute` with pandas/numpy for data manipulation
2. Apply appropriate statistical methods
3. Handle missing data (drop, fill, or flag)
4. Perform requested aggregations or transformations

### Step 5: Visualization Suggestions
If visualization is requested or helpful:
1. Recommend appropriate chart types:
   - Distribution: histogram, box plot, violin plot
   - Relationship: scatter plot, correlation heatmap
   - Composition: pie chart, stacked bar, treemap
   - Trend: line chart, area chart
   - Comparison: bar chart, grouped bar, radar chart
2. Suggest Python libraries: matplotlib, seaborn, plotly

### Step 6: Reporting
Present results in a structured format:
- Key metrics and findings
- Data quality issues found
- Methodology used
- Recommendations for further analysis

## Level 3 — Examples & Edge Cases

### Example 1: CSV Summary
**User:** "分析一下这个CSV文件"
**Execution:**
1. Read CSV with pandas
2. Show shape, columns, dtypes
3. Compute summary statistics
4. Check missing values
5. Present findings

### Example 2: Data Filtering
**User:** "从JSON数据里找出所有价格大于100的商品"
**Execution:**
1. Read JSON file
2. Parse structure (list of dicts, nested, etc.)
3. Apply filter condition
4. Return matching records with count

### Example 3: Visualization Suggestion
**User:** "这些数据适合画什么图？"
**Execution:**
1. Inspect data types and structure
2. Identify categorical vs. numeric columns
3. Suggest appropriate visualizations
4. Provide sample code if requested

### Edge Case 1: Very Large File
**Handling:**
- Read in chunks (pandas chunksize)
- Sample data for initial inspection
- Suggest database or Dask for very large datasets
- Note memory constraints

### Edge Case 2: Malformed Data
**Handling:**
- Detect parsing errors
- Show problematic rows
- Suggest cleaning strategies
- Use robust parsing options (error handling)

### Edge Case 3: Mixed Data Types
**Handling:**
- Detect columns with mixed types
- Suggest type casting or separation
- Note potential data quality issues

### Edge Case 4: Nested JSON
**Handling:**
- Flatten nested structures if needed
- Show schema/structure overview
- Suggest json_normalize for complex nesting

### Edge Case 5: Encoding Issues
**Handling:**
- Detect file encoding (UTF-8, GBK, etc.)
- Try multiple encodings if needed
- Note encoding in output

## Tools Used
- `file_read` / `read_file` — Read data files
- `code_execute` — Execute Python/pandas code for analysis
- `shell` — Run data processing commands
- `data_conversion` — Convert between formats

## Output Format
```
## 数据分析报告

### 数据概览
- 文件: [filename]
- 格式: [format]
- 行数: [rows]
- 列数: [columns]
- 内存占用: [size]

### 字段说明
| 字段名 | 类型 | 非空值 | 说明 |
|--------|------|--------|------|
| col1 | int64 | 1000/1000 | ... |
| col2 | object | 950/1000 | ... |

### 统计摘要
[Key statistics table]

### 数据质量
- 缺失值: [count and percentage]
- 重复行: [count]
- 异常值: [notes]

### 分析结果
[Findings based on user request]

### 可视化建议
[If applicable]

### 代码示例
```python
[Sample code for further analysis]
```
```
