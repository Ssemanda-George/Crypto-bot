#!/usr/bin/env python3
"""
Script to kill any running Python bot processes
"""
import os
import sys
import subprocess

def kill_bot_processes():
    """Kill all running Python processes that might be running the bot"""
    try:
        # Find all Python processes
        try:
            result = subprocess.run(['tasklist'], capture_output=True, text=True, timeout=5)
        except subprocess.TimeoutExpired:
            print("⏱️  Task list command timed out")
            return
        except FileNotFoundError:
            print("❌ 'tasklist' command not found. This script is for Windows only.")
            return
        
        # Check for python.exe processes
        python_found = 'python.exe' in result.stdout.lower()
        pythonw_found = 'pythonw.exe' in result.stdout.lower()
        
        if python_found or pythonw_found:
            print("⚠️  Python processes found. Attempting to kill them...")
            
            try:
                # Kill all python.exe processes
                if python_found:
                    subprocess.run(['taskkill', '/F', '/IM', 'python.exe'], 
                                 capture_output=True, stderr=subprocess.DEVNULL, timeout=5)
                    print("   - Killed python.exe processes")
                
                # Kill all pythonw.exe processes (background Python)
                if pythonw_found:
                    subprocess.run(['taskkill', '/F', '/IM', 'pythonw.exe'], 
                                 capture_output=True, stderr=subprocess.DEVNULL, timeout=5)
                    print("   - Killed pythonw.exe processes")
                
                print("✅ All Python processes have been terminated")
            except subprocess.TimeoutExpired:
                print("⏱️  Kill command timed out. Processes may still be running.")
            except Exception as e:
                print(f"⚠️  Could not kill some processes: {e}")
        else:
            print("✅ No running Python processes found")
            
    except Exception as e:
        print(f"❌ Error: {e}")
        print("\nManual steps to kill Python processes:")
        print("1. Open Task Manager (Ctrl+Shift+Esc)")
        print("2. Find and end all 'python.exe' processes")
        print("3. Try running the bot again")

if __name__ == "__main__":
    kill_bot_processes()

