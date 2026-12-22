# Browser Automation Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Opening or navigating websites (打开网站, open URL, goto, visit)
- Taking screenshots of web pages (截图, screenshot, capture)
- Filling and submitting web forms (填表, fill form, submit, login)
- Extracting data from web pages (爬取, scrape, extract, 抓取)
- Clicking buttons or links on pages (点击, click, 按钮操作)
- Reading page content or text (读取网页, get text, page content)
- Managing browser tabs (标签页, tab, switch tab)
- Exporting pages as PDF (导出PDF, export PDF)
- Automated browsing workflows (自动化浏览, browser automation)

**Keywords (Chinese):** 浏览器, 网页, 打开, 截图, 填表, 爬取, 抓取, 点击, 登录, 自动化, 标签页
**Keywords (English):** browser, web, open, navigate, screenshot, fill, form, scrape, click, login, automation, tab, PDF

## Level 2 — Execution Steps

### Step 1: Browser Initialization
1. Check if `browser` (BrowserController) is available on the agent
2. If not available, inform user that Playwright is not installed
3. Determine browser engine (chromium/firefox/webkit) and headless mode
4. Create new tab if needed

### Step 2: Navigation
1. Use `browser.goto(url, wait=..., timeout=...)` to navigate
2. Choose wait strategy:
   - LOAD: wait for full page load (default)
   - DOMCONTENTLOADED: wait for DOM only (faster)
   - NETWORKIDLE: wait for no network activity (SPA-friendly)
   - NONE: don't wait at all
3. Handle slow pages with explicit timeout

### Step 3: Interaction
Based on user request:
- **Click:** `browser.click(selector)` - use CSS selectors
- **Type text:** `browser.type_text(selector, text, clear=True)`
- **Fill form:** `browser.fill_form(fields)` - batch fill multiple fields
  - Field types: text, password, select, checkbox, radio, file
- **Wait and retry:** for dynamic content, use retry with small delays

### Step 4: Data Extraction
- **Text:** `browser.get_text()` - get all visible text
- **HTML:** `browser.get_html()` - get raw HTML
- **Query elements:** `browser.query(selector)` - find specific elements
  - Returns ElementInfo: tag, text, attributes, selector, visible, enabled
- **Screenshot:** `browser.screenshot(selector=None, full_page=False, save_path=None)`

### Step 5: Tab Management
- `browser.list_tabs()` - show all open tabs
- `browser.switch_tab(tab_id)` - switch to specific tab
- `browser.close_tab(tab_id)` - close a tab
- `browser.new_tab(url=None)` - open new tab

### Step 6: Cleanup
- Close browser when done: `browser.close()`
- Or leave open for follow-up interactions

## Level 3 — Examples & Edge Cases

### Example 1: Simple Page Visit
**User:** "打开百度搜索一下Python教程"
**Execution:**
1. `browser.new_tab(url="https://www.baidu.com")`
2. `browser.type_text("#kw", "Python教程")`
3. `browser.click("#su")`
4. `browser.screenshot(save_path="baidu_result.png")`

### Example 2: Login Flow
**User:** "帮我登录GitHub"
**Execution:**
1. `browser.goto("https://github.com/login")`
2. Fill login form with credentials
3. Click submit, verify login success

### Example 3: Data Scraping
**User:** "抓取这个页面上所有商品价格"
**Execution:**
1. `browser.goto(url)`
2. `elements = browser.query(".price")`
3. Extract text from each element, return structured list

### Edge Case 1: Page Requires Login
**Handling:** Detect login redirect, ask user for credentials or cookie, use `browser.set_cookies()` if available

### Edge Case 2: Dynamic/SPA Content
**Handling:** Use NETWORKIDLE wait strategy, retry element queries with delays

### Edge Case 3: Playwright Not Installed
**Handling:** Graceful degradation to httpx + BeautifulSoup, suggest `pip install playwright && playwright install`

### Edge Case 4: Anti-Bot Detection
**Handling:** Slow down interactions, use headless=False, set realistic user-agent and viewport

## Tools Used
- `browser.new_tab()` / `browser.goto()` - Navigation
- `browser.click()` / `browser.type_text()` / `browser.fill_form()` - Interaction
- `browser.query()` / `browser.get_text()` - Extraction
- `browser.screenshot()` / `browser.export_pdf()` - Capture
- `browser.list_tabs()` / `browser.switch_tab()` - Tab management
