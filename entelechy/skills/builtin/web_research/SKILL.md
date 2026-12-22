# Web Research Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Searching for information on the internet (搜索, search, find, lookup)
- Fetching and reading web pages (网页, fetch, read URL, scrape)
- Summarizing content from multiple sources (总结, summarize, compare sources)
- Current events, news, or real-time data (新闻, latest, today, current)
- Fact-checking or verifying claims (验证, verify, fact check)
- Research on companies, products, people, or topics (研究, research, investigate)

**Keywords (Chinese):** 搜索, 查找, 网页, 网站, 新闻, 最新, 实时, 验证, 研究, 调查, 对比, 来源
**Keywords (English):** search, lookup, web, website, news, latest, current, verify, research, investigate, compare sources

## Level 2 — Execution Steps

### Step 1: Query Analysis
Analyze the user's request to determine:
1. What specific information is being sought
2. Whether the query is time-sensitive (needs latest info)
3. Whether multiple sources are needed for verification
4. Whether the query is factual (yes/no) or exploratory (overview)

### Step 2: Search Strategy
- For broad topics: Use `web_search` to get multiple relevant URLs
- For specific pages: Use `web_fetch` directly if URL is known
- For current events: Always use `web_search` first, then fetch top results
- For verification: Search for at least 2 independent sources

### Step 3: Information Retrieval
1. Call `web_search` with the query (translated to English if needed for better results)
2. Review search results for relevance and credibility
3. Call `web_fetch` on the most promising URLs (up to 3)
4. Extract key information from each page

### Step 4: Synthesis & Summary
1. Cross-reference information from multiple sources
2. Identify consensus vs. conflicting information
3. Summarize findings in a structured format:
   - Key findings (bullet points)
   - Sources consulted (with URLs)
   - Confidence level (high/medium/low)
   - Any caveats or limitations

### Step 5: Citation
Always cite sources using format: `[Source Title](URL)`

## Level 3 — Examples & Edge Cases

### Example 1: Simple Search
**User:** "搜索一下最近的AI新闻"
**Execution:**
1. `web_search(query="latest AI news 2024")`
2. Fetch top 3 results
3. Summarize key developments

### Example 2: Fact Verification
**User:** "验证一下：Python 3.13 什么时候发布？"
**Execution:**
1. `web_search(query="Python 3.13 release date")`
2. Fetch official Python.org and PEP pages
3. Cross-reference multiple sources
4. Provide definitive answer with citations

### Example 3: Multi-source Research
**User:** "研究一下中亚五国的电商市场规模"
**Execution:**
1. Search for each country's e-commerce market size
2. Fetch reports from World Bank, Statista, local sources
3. Compile comparative table
4. Note data gaps and currency conversions

### Edge Case 1: Search Returns No Results
**Handling:**
- Try alternative keywords or English translation
- Broaden the search query
- Inform user that information may not be publicly available

### Edge Case 2: Paywalled Content
**Handling:**
- Note the paywall in summary
- Try to find open-access alternatives
- Summarize what is accessible from the preview

### Edge Case 3: Conflicting Information
**Handling:**
- Present all viewpoints with sources
- Indicate which source is more authoritative (e.g., official vs. blog)
- Ask user if they want deeper investigation

### Edge Case 4: Time-sensitive Query
**Handling:**
- Always include the date of information retrieval
- Note if information may be outdated
- Suggest re-checking for latest updates

## Tools Used
- `web_search` — Search the web for relevant pages
- `web_fetch` — Fetch and extract content from a URL
- `web_enhanced` — Advanced web browsing with JavaScript support

## Output Format
```
## 研究结果

### 关键发现
- [Finding 1]
- [Finding 2]
- ...

### 信息来源
1. [Source Title](URL) — [Date]
2. [Source Title](URL) — [Date]

### 可信度评估
- 高/中/低

### 备注
[Any caveats or limitations]
```
