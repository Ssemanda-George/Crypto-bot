#!/bin/bash
# CryptoPulse Bot Launcher for Linux/Mac

echo "========================================"
echo "   CryptoPulse Bot Launcher"
echo "========================================"
echo ""

# Check if virtual environment exists
if [ ! -d ".venv" ]; then
    echo "Creating virtual environment..."
    python3 -m venv .venv
fi

# Activate virtual environment
echo "Activating virtual environment..."
source .venv/bin/activate

# Install/update dependencies
echo ""
echo "Installing dependencies..."
pip install -r requirements.txt --quiet

# Kill any existing bot processes
echo ""
echo "Checking for existing bot instances..."
pkill -f CryptoPulse_bot.py || true

# Wait a moment for processes to be killed
sleep 2

# Run the bot
echo ""
echo "Starting CryptoPulse Bot..."
echo "Press Ctrl+C to stop the bot"
echo ""
python CryptoPulse_bot.py

# If bot exits, show message
echo ""
echo "Bot has stopped."

