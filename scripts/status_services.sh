#!/bin/bash
eval "$(/opt/homebrew/bin/brew shellenv)"
echo "=== 1. Brew Middleware Services ==="
brew services list | grep -E "postgresql@16|redis|nginx"

echo ""
echo "=== 2. Backend Gunicorn Process ==="
ps aux | grep -E "gunicorn app\.(novadev|main):app|novadev-api" | grep -v grep || echo "Backend not running!"

echo ""
echo "=== 3. Open Ports Check ==="
netstat -anp tcp | grep -E "(5432|6380|8986|9096)" | grep LISTEN

echo ""
echo "=== 4. Health Check ==="
curl -s http://127.0.0.1:9096/api/v1/health || echo "API not responding!"
echo ""
