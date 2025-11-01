#!/usr/bin/env python3
"""
Quick test script to verify the bot can be imported and basic functions work
"""
import sys
import os

def test_imports():
    """Test if all required modules can be imported"""
    print("Testing imports...")
    try:
        import requests
        print("[OK] requests imported")
    except ImportError as e:
        print(f"[ERROR] Failed to import requests: {e}")
        return False
    
    try:
        import pandas
        print("[OK] pandas imported")
    except ImportError as e:
        print(f"[ERROR] Failed to import pandas: {e}")
        return False
    
    try:
        from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
        print("[OK] telegram imported")
    except ImportError as e:
        print(f"[ERROR] Failed to import telegram: {e}")
        return False
    
    return True

def test_bot_file():
    """Test if the bot file can be compiled"""
    print("\nTesting bot file...")
    import py_compile
    try:
        py_compile.compile('CryptoPulse_bot.py', doraise=True)
        print("[OK] CryptoPulse_bot.py compiled successfully")
        return True
    except py_compile.PyCompileError as e:
        print(f"[ERROR] Compilation error: {e}")
        return False
    except FileNotFoundError:
        print("[ERROR] CryptoPulse_bot.py not found")
        return False

def test_price_function():
    """Test if price fetching function works"""
    print("\nTesting price fetching...")
    try:
        import requests
        url = "https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd"
        response = requests.get(url, timeout=5)
        if response.status_code == 200:
            print("[OK] Price API is accessible")
            return True
        else:
            print(f"[ERROR] Price API returned status {response.status_code}")
            return False
    except Exception as e:
        print(f"[ERROR] Price API test failed: {e}")
        return False

def main():
    print("=" * 50)
    print("  CryptoPulse Bot - Quick Test")
    print("=" * 50)
    print()
    
    all_passed = True
    
    # Test imports
    if not test_imports():
        all_passed = False
    
    # Test bot file
    if not test_bot_file():
        all_passed = False
    
    # Test API
    api_test = test_price_function()
    if not api_test:
        print("[WARNING] API test failed. Check your internet connection.")
    
    print()
    print("=" * 50)
    if all_passed:
        print("[SUCCESS] All tests passed! Bot should run without issues.")
    else:
        print("[FAILURE] Some tests failed. Please fix the errors above.")
    print("=" * 50)
    
    return all_passed

if __name__ == "__main__":
    success = main()
    sys.exit(0 if success else 1)

