@echo off
echo Warming up MCP servers...

start /B npx -y mcp-pixabay-server > nul 2>&1
timeout /t 1 > nul
taskkill /F /IM node.exe > nul 2>&1

echo Done