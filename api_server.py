from fastapi import FastAPI, HTTPException, Query
from typing import List, Optional
import requests
import pandas as pd
import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

app = FastAPI(title="CryptoPulse API")

# Configuration and helpers (kept minimal and independent from bot main to avoid import side-effects)
COINGECKO_URL = "https://api.coingecko.com/api/v3"
REQUEST_TIMEOUT = 10
executor = ThreadPoolExecutor(max_workers=8)

COIN_IDS = {
    'btc': 'bitcoin',
    'eth': 'ethereum',
    'bnb': 'binancecoin',
    'sol': 'solana',
    'ada': 'cardano',
    'matic': 'matic-network',
    'dot': 'polkadot',
    'avax': 'avalanche-2',
    'link': 'chainlink',
    'ltc': 'litecoin',
    'xrp': 'ripple',
    'doge': 'dogecoin',
    'shib': 'shiba-inu',
    'atom': 'cosmos'
}

def validate_symbol(symbol: str):
    s = symbol.lower()
    return (s, COIN_IDS.get(s)) if s in COIN_IDS else (None, None)

def fetch_price_sync(symbol: str):
    s, coin_id = validate_symbol(symbol)
    if not s or not coin_id:
        return None
    try:
        url = f"{COINGECKO_URL}/simple/price?ids={coin_id}&vs_currencies=usd&include_24hr_change=true"
        r = requests.get(url, timeout=REQUEST_TIMEOUT)
        r.raise_for_status()
        data = r.json()
        if coin_id in data and "usd" in data[coin_id]:
            return {"symbol": s.upper(), "price": float(data[coin_id]["usd"]), "change_24h": float(data[coin_id].get("usd_24h_change", 0))}
        return None
    except Exception:
        return None

async def fetch_price(symbol: str):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(executor, fetch_price_sync, symbol)

def get_binance_pairs(symbol: str):
    up = symbol.upper()
    return [f"{up}USDT", f"{up}BUSD"]

def fetch_binance_klines_sync(symbol: str, interval: str = "1h", limit: int = 100):
    for pair in get_binance_pairs(symbol):
        try:
            url = f"https://api.binance.com/api/v3/klines?symbol={pair}&interval={interval}&limit={limit}"
            r = requests.get(url, timeout=REQUEST_TIMEOUT)
            if r.status_code == 200:
                r.raise_for_status()
                return r.json()
        except Exception:
            continue
    return None

def calculate_rsi_from_closes(closes, period=14):
    series = pd.Series(closes)
    if len(series) < period + 1:
        return None
    delta = series.diff()
    gain = delta.where(delta > 0, 0)
    loss = -delta.where(delta < 0, 0)
    avg_gain = gain.rolling(period).mean()
    avg_loss = loss.rolling(period).mean()
    rs = avg_gain / avg_loss
    rsi = 100 - (100 / (1 + rs))
    last = rsi.iloc[-1]
    return None if pd.isna(last) else float(last)

def get_signal_analysis(rsi: float, price_change_pct: float):
    if rsi < 30:
        return {"signal_type": "buy", "recommendation": "Consider buying, RSI oversold"}
    if rsi > 70:
        return {"signal_type": "sell", "recommendation": "Consider selling, RSI overbought"}
    return {"signal_type": "neutral", "recommendation": "Wait for clearer signal"}

def generate_signal_json_sync(symbol: str):
    try:
        data = fetch_binance_klines_sync(symbol)
        if not data:
            return None
        closes = [float(c[4]) for c in data]
        if len(closes) < 15:
            return None
        rsi = calculate_rsi_from_closes(closes)
        if rsi is None:
            return None
        current_price = closes[-1]
        price_24h_ago = closes[0] if len(closes) >= 24 else closes[0]
        price_change_pct = ((current_price - price_24h_ago) / price_24h_ago) * 100
        analysis = get_signal_analysis(rsi, price_change_pct)
        return {
            "symbol": symbol.upper(),
            "rsi": round(rsi, 2),
            "signal_type": analysis["signal_type"],
            "recommendation": analysis["recommendation"],
            "price_change_pct": round(price_change_pct, 4),
            "current_price": float(current_price)
        }
    except Exception:
        return None

async def generate_signal_json(symbol: str):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(executor, generate_signal_json_sync, symbol)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/price")
async def price_endpoint(symbols: Optional[str] = Query(None, description="Comma separated symbols, e.g. btc,eth")):
    if not symbols:
        symbols_list = ["btc", "eth", "bnb"]
    else:
        symbols_list = [s.strip().lower() for s in symbols.replace(';', ',').split(',') if s.strip()]

    tasks = [fetch_price(s) for s in symbols_list]
    results = await asyncio.gather(*tasks)
    out = {}
    for s, res in zip(symbols_list, results):
        out[s] = res
    return out


@app.get("/signal")
async def signal_endpoint(symbols: Optional[str] = Query(None, description="Comma separated symbols, e.g. btc,eth")):
    if not symbols:
        symbols_list = ["btc", "eth", "bnb"]
    else:
        symbols_list = [s.strip().lower() for s in symbols.replace(';', ',').split(',') if s.strip()]

    tasks = [generate_signal_json(s) for s in symbols_list]
    results = await asyncio.gather(*tasks)
    out = {}
    for s, res in zip(symbols_list, results):
        out[s] = res
    return out
