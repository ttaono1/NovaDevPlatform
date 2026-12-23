#!/bin/bash
eval "$(/opt/homebrew/bin/brew shellenv)"
echo "Restarting Backend..."
launchctl unload ~/Library/LaunchAgents/com.ai-testops.backend.plist 2>/dev/null || true
pkill -f "gunicorn app\.(novadev|main):app" 2>/dev/null || true
sleep 1
launchctl load ~/Library/LaunchAgents/com.ai-testops.backend.plist

echo "Restarting Nginx..."
brew services restart nginx

echo "Done! Checking status..."
sleep 2
curl -s http://127.0.0.1:9096/api/v1/health
echo ""
