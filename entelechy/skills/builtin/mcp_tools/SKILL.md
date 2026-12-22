# MCP Tools Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Connecting to MCP servers (MCP, 连接服务器, connect server)
- Using tools from external MCP servers (外部工具, external tool, MCP tool)
- Discovering available MCP tools (发现工具, discover tools, list MCP tools)
- Managing MCP server connections (管理连接, manage servers, add/remove server)
- Caching MCP tool results (缓存, cache, MCP cache)
- Configuring MCP transport (HTTP, SSE, stdio)

**Keywords (Chinese):** MCP, 外部工具, 服务器连接, 发现工具, 缓存, 传输协议
**Keywords (English):** MCP, external tool, server, connect, discover, cache, transport, HTTP, SSE, stdio

## Level 2 — Execution Steps

### Step 1: Check MCP Availability
1. Check if `mcp_manager` is available on the agent
2. If not available, inform user that MCP requires MCPManager initialization
3. `mcp_manager.get_status()` - check current server connections

### Step 2: Add MCP Server
```python
config = MCPServerConfig(
    name="my-server",
    transport=TransportType.HTTP,
    url="http://localhost:8080/mcp",
    headers={"Authorization": "Bearer ..."},
    timeout=30.0,
    auto_reconnect=True,
)
mcp_manager.add_server(config)
```
Transport types: HTTP, SSE (Server-Sent Events), STDIO (subprocess)

### Step 3: Discover Tools
1. `mcp_manager.refresh_tools(server_name)` - discover tools from server
2. `mcp_manager.all_tools` - list all available tools across servers
3. Each tool has: name, description, input_schema

### Step 4: Invoke MCP Tool
```python
result = await mcp_manager.invoke_tool(
    tool_name="weather_query",
    arguments={"city": "Beijing"},
    use_cache=True,  # Use cached result if available
)
```

### Step 5: Cache Management
- `mcp_manager.invoke_tool(..., use_cache=True)` - Use cached results (LRU + TTL)
- Cache auto-invalidates after TTL (default 300s)
- `mcp_manager.close()` - Close all server connections

### Step 6: Server Management
- `mcp_manager.remove_server(name)` - Remove server
- `mcp_manager.ping(server_name)` - Health check
- `mcp_manager.servers` - List all configured servers
- `mcp_manager.connected_servers` - List active connections

## Level 3 — Examples & Edge Cases

### Example 1: Connect Weather Server
**User:** "连接天气MCP服务器查北京天气"
**Execution:**
1. add_server(MCPServerConfig(name="weather", transport=HTTP, url=...))
2. refresh_tools("weather")
3. invoke_tool("get_weather", {"city": "Beijing"})

### Example 2: Multi-server Tool Discovery
**User:** "看看有哪些MCP工具可用"
**Execution:**
1. refresh_tools() - refresh all servers
2. all_tools - list all discovered tools with descriptions

### Example 3: Cached Invocation
**User:** "再查一次北京天气（应该走缓存）"
**Execution:**
1. invoke_tool("get_weather", {"city": "Beijing"}, use_cache=True)
2. Cache hit: instant return, no server call

### Edge Case 1: Server Unreachable
**Handling:** auto_reconnect=True enables exponential backoff retry, invoke_tool returns error after max_retries

### Edge Case 2: Tool Not Found
**Handling:** List available tools, suggest similar names, check if server is connected

### Edge Case 3: MCPManager Not Available
**Handling:** Inform user, suggest initializing MCPManager with MCP server configs

## Tools Used
- `mcp_manager.add_server/remove_server()` - Server management
- `mcp_manager.invoke_tool()` - Tool invocation with caching
- `mcp_manager.refresh_tools()` - Tool discovery
- `mcp_manager.ping()` - Health check
- `mcp_manager.get_status()` - Status overview
