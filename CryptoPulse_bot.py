import os
import logging
import signal
import sys
import asyncio
import concurrent.futures
import requests
import pandas as pd
import json
from datetime import datetime, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes
from dotenv import load_dotenv

# Configure logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# === CONFIGURATION ===
load_dotenv()
TELEGRAM_TOKEN = os.getenv("BOT_TOKEN")

if not TELEGRAM_TOKEN:
    logger.error("BOT_TOKEN not found in environment variables.")
    sys.exit(1)

# API Endpoints
COINGECKO_URL = "https://api.coingecko.com/api/v3"
NEWS_API = "https://min-api.cryptocompare.com/data/v2/news/?lang=EN"
REQUEST_TIMEOUT = 10  # seconds

# Auto update intervals (in seconds)
AUTO_PRICE_INTERVAL = 60  # 1 minute (fast mode)
AUTO_SIGNAL_INTERVAL = 120  # 2 minutes (fast mode)
PROACTIVE_ALERT_THRESHOLD = 3.0  # Alert if price changes by 3% or more

# Thread pool for non-blocking API calls
executor = concurrent.futures.ThreadPoolExecutor(max_workers=10)

# User subscriptions storage (in-memory, can be replaced with database)
user_subscriptions = {}  # {user_id: {'price_coins': [list], 'signal_coins': [list], 'price_enabled': bool, 'signal_enabled': bool}}

# Track last prices for proactive alerts
last_prices = {}  # {symbol: price}

# Coin symbol to CoinGecko ID mapping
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

# === BOT COMMANDS ===

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        keyboard = [
            [InlineKeyboardButton("💰 Price", callback_data="price_menu")],
            [InlineKeyboardButton("📈 Trading Signal", callback_data="signal_menu")],
            [InlineKeyboardButton("📰 Crypto News", callback_data="news")],
            [InlineKeyboardButton("💎 Subscribe (VIP)", callback_data="subscribe")],
        ]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        # Initialize user subscription if not exists
        user_id = update.effective_user.id
        if user_id not in user_subscriptions:
            user_subscriptions[user_id] = {
                'price_coins': [],
                'signal_coins': [],
                'price_enabled': False,
                'signal_enabled': False
            }
        
        await update.message.reply_text(
            "👋 *Welcome to CryptoPulse Bot\\!*\\n\\n"
            "Get live prices, signals, and crypto news\\.\\n"
            "✨ *New:* Auto price & signal updates\\!\\n"
            "Use /autoprice and /autosignal to enable\\.\\n\\n"
            "_Tap a button below to continue:_",
            parse_mode="MarkdownV2",
            reply_markup=reply_markup
        )
    except Exception as e:
        logger.error(f"Error in start command: {e}")
        await update.message.reply_text("⚠️ An error occurred. Please try again.")

# === HELPER FUNCTIONS ===

def format_price_change(change_24h):
    """Helper: Format price change with emoji and sign"""
    if change_24h > 0:
        return {"emoji": "📈", "sign": "+"}
    elif change_24h < 0:
        return {"emoji": "📉", "sign": ""}
    else:
        return {"emoji": "⚖️", "sign": ""}

def format_price_message(symbol, price_data):
    """Helper: Format price data into message string"""
    if not price_data:
        return None
    
    symbol_escaped = symbol.upper().replace('-', '\\-').replace('.', '\\.')
    price = price_data["price"]
    change_24h = price_data.get("change_24h", 0)
    change_info = format_price_change(change_24h)
    
    return (f"💰 *{symbol_escaped} Price*\n\n"
            f"Price: *${price:,.2f}*\n"
            f"24h Change: {change_info['emoji']} *{change_info['sign']}{change_24h:.2f}%*")

def format_signal_data(rsi, signal_type, recommendation, price_change_pct, current_price):
    """Helper: Format signal data into message string"""
    price_change_emoji = "📈" if price_change_pct > 0 else "📉" if price_change_pct < 0 else "⚖️"
    price_change_sign = "+" if price_change_pct > 0 else ""
    
    return (f"RSI: *{rsi:.2f}* → {signal_type}\n\n"
            f"Trend: {price_change_emoji} *{price_change_sign}{price_change_pct:.2f}%* (24h)\n"
            f"Price: *${current_price:,.2f}*\n\n"
            f"💡 {recommendation}")

def get_signal_analysis(rsi, price_change_pct):
    """Helper: Analyze RSI and price change to determine signal type and recommendation"""
    if rsi < 30:
        signal_type = "*Buy Zone* 📈"
        recommendation = "Consider buying, RSI indicates oversold"
    elif rsi > 70:
        signal_type = "*Sell Zone* 📉"
        recommendation = "Consider selling, RSI indicates overbought"
    else:
        signal_type = "*Neutral* ⚖️"
        recommendation = "Wait for clearer signal"
    
    return {
        "signal_type": signal_type,
        "recommendation": recommendation,
        "rsi": rsi,
        "price_change_pct": price_change_pct
    }

def validate_symbol(symbol):
    """Helper: Validate if symbol exists in COIN_IDS"""
    symbol_lower = symbol.lower()
    if symbol_lower in COIN_IDS:
        return symbol_lower, COIN_IDS[symbol_lower]
    return None, None

async def fetch_multiple_prices(symbols):
    """Helper: Fetch prices for multiple symbols concurrently"""
    if not symbols:
        return {}
    
    tasks = [get_price(symbol) for symbol in symbols]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    
    price_dict = {}
    for symbol, result in zip(symbols, results):
        if isinstance(result, Exception):
            logger.error(f"Error fetching price for {symbol}: {result}")
            price_dict[symbol] = None
        else:
            price_dict[symbol] = result
    
    return price_dict

def generate_signal_json_sync(symbol):
    """Return structured signal data (JSON-serializable dict) for a symbol."""
    try:
        data = fetch_binance_klines(symbol)
        if not data:
            return None

        closes = [float(c[4]) for c in data]
        if len(closes) < 15:
            return None

        last_rsi = calculate_rsi(closes)
        if last_rsi is None:
            return None

        current_price = closes[-1]
        price_24h_ago = closes[0] if len(closes) >= 24 else closes[0]
        price_change_pct = ((current_price - price_24h_ago) / price_24h_ago) * 100

        analysis = get_signal_analysis(last_rsi, price_change_pct)

        return {
            "symbol": symbol.upper(),
            "rsi": round(float(last_rsi), 2),
            "signal_type": analysis["signal_type"],
            "recommendation": analysis["recommendation"],
            "price_change_pct": round(float(price_change_pct), 4),
            "current_price": float(current_price)
        }
    except Exception as e:
        logger.error(f"Error generating JSON signal for {symbol}: {e}")
        return None

async def generate_signal_json(symbol):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(executor, generate_signal_json_sync, symbol)

def get_binance_symbol_pair(symbol):
    """Helper: Get Binance trading pair for symbol (try USDT first, then BUSD)"""
    symbol_upper = symbol.upper()
    pairs = [
        f"{symbol_upper}USDT",
        f"{symbol_upper}BUSD"
    ]
    return pairs

# === PRICE CHECKER ===

def get_price_sync(symbol):
    """Synchronous price fetching (for executor) - Uses helper functions"""
    try:
        # Validate symbol using helper function
        symbol_lower, coin_id = validate_symbol(symbol)
        if not symbol_lower or not coin_id:
            logger.error(f"Unknown symbol: {symbol}")
            return None
        
        url = f"{COINGECKO_URL}/simple/price?ids={coin_id}&vs_currencies=usd&include_24hr_change=true"
        r = requests.get(url, timeout=REQUEST_TIMEOUT)
        r.raise_for_status()
        data = r.json()
        
        if coin_id in data and "usd" in data[coin_id]:
            price = data[coin_id]["usd"]
            change_24h = data[coin_id].get("usd_24h_change", 0)
            logger.info(f"Successfully fetched price for {symbol_lower}: ${price}, 24h change: {change_24h}%")
            return {"price": price, "change_24h": change_24h}
        else:
            logger.error(f"Unexpected API response structure: {data}")
            return None
    except requests.exceptions.Timeout:
        logger.error(f"Timeout fetching price for {symbol}")
        return None
    except requests.exceptions.RequestException as e:
        logger.error(f"Network error fetching price for {symbol}: {e}")
        return None
    except Exception as e:
        logger.error(f"Error fetching price for {symbol}: {e}")
        return None

async def get_price(symbol):
    """Async wrapper for price fetching"""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(executor, get_price_sync, symbol)

async def price_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        await query.answer()
        keyboard = [
            [InlineKeyboardButton("BTC", callback_data="price_btc"),
             InlineKeyboardButton("ETH", callback_data="price_eth"),
             InlineKeyboardButton("BNB", callback_data="price_bnb")],
            [InlineKeyboardButton("SOL", callback_data="price_sol"),
             InlineKeyboardButton("ADA", callback_data="price_ada"),
             InlineKeyboardButton("MATIC", callback_data="price_matic")],
            [InlineKeyboardButton("DOT", callback_data="price_dot"),
             InlineKeyboardButton("AVAX", callback_data="price_avax"),
             InlineKeyboardButton("LINK", callback_data="price_link")],
            [InlineKeyboardButton("LTC", callback_data="price_ltc"),
             InlineKeyboardButton("XRP", callback_data="price_xrp"),
             InlineKeyboardButton("DOGE", callback_data="price_doge")],
            [InlineKeyboardButton("⬅️ Back", callback_data="back_home")]
        ]
        await query.edit_message_text("💰 *Select a coin to check price\\:*",
                                      parse_mode="MarkdownV2",
                                      reply_markup=InlineKeyboardMarkup(keyboard))
    except Exception as e:
        logger.error(f"Error in price_menu: {e}")
        await query.answer("An error occurred", show_alert=True)

async def show_price(update: Update, context: ContextTypes.DEFAULT_TYPE, symbol):
    """Fast mode: Answer immediately, fetch in background"""
    try:
        query = update.callback_query
        # Answer immediately for instant feedback
        await query.answer()
        
        # Validate symbol
        symbol_lower, coin_id = validate_symbol(symbol)
        if not symbol_lower:
            symbol_escaped = symbol.upper()
            await query.edit_message_text(
                f"❌ Unknown symbol: *{symbol_escaped}*\\.\n\nPlease select a valid coin\\.",
                parse_mode="MarkdownV2"
            )
            return
        
        # Show loading message instantly
        symbol_escaped = symbol_lower.upper().replace('-', '\\-').replace('.', '\\.')
        await query.edit_message_text(f"⏳ Fetching {symbol_escaped} price\\.\\.\\.",
                                      parse_mode="MarkdownV2")
        
        # Fetch price asynchronously (non-blocking) using helper function
        price_data = await get_price(symbol_lower)
        msg = format_price_message(symbol_lower, price_data)
        
        if not msg:
            msg = f"❌ Unable to fetch {symbol_escaped} price\\.\n\nPlease try again later\\."
        
        await query.edit_message_text(msg, parse_mode="MarkdownV2")
    except Exception as e:
        logger.error(f"Error in show_price: {e}")
        try:
            await query.answer("An error occurred", show_alert=True)
        except:
            pass

# === SIGNAL GENERATOR ===

def calculate_rsi(closes, period=14):
    """Helper: Calculate RSI from price closes"""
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
    last_rsi = rsi.iloc[-1]
    
    if pd.isna(last_rsi):
        return None
    
    return last_rsi

def fetch_binance_klines(symbol, interval="1h", limit=100):
    """Helper: Fetch klines data from Binance API"""
    pairs = get_binance_symbol_pair(symbol)
    
    for symbol_pair in pairs:
        try:
            url = f"https://api.binance.com/api/v3/klines?symbol={symbol_pair}&interval={interval}&limit={limit}"
            response = requests.get(url, timeout=REQUEST_TIMEOUT)
            
            if response.status_code == 200:
                response.raise_for_status()
                return response.json()
        except requests.RequestException as e:
            logger.debug(f"Failed to fetch {symbol_pair}: {e}")
            continue
    
    return None

def generate_signal_sync(symbol):
    """Synchronous signal generation (for executor) - Uses helper functions"""
    try:
        # Fetch klines data using helper
        data = fetch_binance_klines(symbol)
        
        if not data:
            return "⚠️ No data available\\."
        
        closes = [float(c[4]) for c in data]
        
        if len(closes) < 15:
            return "⚠️ Insufficient data for signal\\."

        # Calculate RSI using helper function
        last_rsi = calculate_rsi(closes)
        
        if last_rsi is None:
            return "⚠️ Unable to calculate signal\\."

        # Get current price and calculate price change
        current_price = closes[-1]
        price_24h_ago = closes[0] if len(closes) >= 24 else closes[0]
        price_change_pct = ((current_price - price_24h_ago) / price_24h_ago) * 100

        # Get signal analysis using helper function
        signal_analysis = get_signal_analysis(last_rsi, price_change_pct)
        
        # Format signal message using helper function
        signal = format_signal_data(
            signal_analysis["rsi"],
            signal_analysis["signal_type"],
            signal_analysis["recommendation"],
            signal_analysis["price_change_pct"],
            current_price
        )
        
        logger.info(f"Generated signal for {symbol}: RSI={last_rsi:.2f}, Change={price_change_pct:.2f}%")
        return signal
        
    except requests.RequestException as e:
        logger.error(f"Network error in generate_signal for {symbol}: {e}")
        return "⚠️ Network error generating signal\\."
    except Exception as e:
        logger.error(f"Error generating signal for {symbol}: {e}")
        return "⚠️ Error generating signal\\."

async def signal_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        await query.answer()
        keyboard = [
            [InlineKeyboardButton("BTC", callback_data="signal_btc"),
             InlineKeyboardButton("ETH", callback_data="signal_eth"),
             InlineKeyboardButton("BNB", callback_data="signal_bnb")],
            [InlineKeyboardButton("SOL", callback_data="signal_sol"),
             InlineKeyboardButton("ADA", callback_data="signal_ada"),
             InlineKeyboardButton("MATIC", callback_data="signal_matic")],
            [InlineKeyboardButton("DOT", callback_data="signal_dot"),
             InlineKeyboardButton("AVAX", callback_data="signal_avax"),
             InlineKeyboardButton("LINK", callback_data="signal_link")],
            [InlineKeyboardButton("LTC", callback_data="signal_ltc"),
             InlineKeyboardButton("XRP", callback_data="signal_xrp"),
             InlineKeyboardButton("DOGE", callback_data="signal_doge")],
            [InlineKeyboardButton("⬅️ Back", callback_data="back_home")]
        ]
        await query.edit_message_text("📊 *Choose a coin for signal\\:*",
                                      parse_mode="MarkdownV2",
                                      reply_markup=InlineKeyboardMarkup(keyboard))
    except Exception as e:
        logger.error(f"Error in signal_menu: {e}")
        await query.answer("An error occurred", show_alert=True)

async def generate_signal(symbol):
    """Async wrapper for signal generation"""
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(executor, generate_signal_sync, symbol)

async def show_signal(update: Update, context: ContextTypes.DEFAULT_TYPE, symbol):
    """Fast mode: Answer immediately, fetch in background"""
    try:
        query = update.callback_query
        # Answer immediately for instant feedback
        await query.answer()
        
        # Show loading message instantly
        symbol_escaped = symbol.upper().replace('-', '\\-').replace('.', '\\.')
        await query.edit_message_text(f"⏳ Calculating {symbol_escaped} signal\\.\\.\\.",
                                      parse_mode="MarkdownV2")
        
        # Generate signal asynchronously (non-blocking)
        signal_text = await generate_signal(symbol)
        await query.edit_message_text(f"📊 *{symbol_escaped} Trading Signal:*\n\n{signal_text}",
                                      parse_mode="MarkdownV2")
    except Exception as e:
        logger.error(f"Error in show_signal: {e}")
        try:
            await query.answer("An error occurred", show_alert=True)
        except:
            pass

# === NEWS ===

async def show_news(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Fast mode: Answer immediately, fetch news in background"""
    try:
        query = update.callback_query
        # Answer immediately for instant feedback
        await query.answer()
        
        # Show loading message
        await query.edit_message_text("⏳ Fetching latest crypto news\\.\\.\\.", parse_mode="MarkdownV2")
        
        # Fetch news in background
        def fetch_news():
            try:
                response = requests.get(NEWS_API, timeout=REQUEST_TIMEOUT)
                response.raise_for_status()
                return response.json()
            except Exception as e:
                logger.error(f"Error fetching news: {e}")
                return None
        
        loop = asyncio.get_event_loop()
        data = await loop.run_in_executor(executor, fetch_news)
        
        if data and "Data" in data and len(data["Data"]) > 0:
            headlines = []
            for article in data["Data"][:5]:
                title = article.get("title", "No title")
                # Escape MarkdownV2 special characters
                title = title.replace('*', '\\*').replace('_', '\\_').replace('[', '\\[').replace(']', '\\]').replace('(', '\\(').replace(')', '\\)').replace('~', '\\~').replace('`', '\\`').replace('>', '\\>').replace('#', '\\#').replace('+', '\\+').replace('-', '\\-').replace('=', '\\=').replace('|', '\\|').replace('{', '\\{').replace('}', '\\}').replace('.', '\\.').replace('!', '\\!')
                headlines.append(title)
            
            if headlines:
                message = "📰 *Top Crypto News:*\\n\\n" + "\\n\\n".join([f"• {h}" for h in headlines])
            else:
                message = "❌ No news available at the moment\\."
        else:
            message = "❌ Could not fetch news at the moment\\."
        
        await query.edit_message_text(message, parse_mode="MarkdownV2")
    except Exception as e:
        logger.error(f"Error in show_news: {e}")
        await query.answer("An error occurred", show_alert=True)

# === AUTO UPDATE FUNCTIONS ===

async def send_auto_price_update(context: ContextTypes.DEFAULT_TYPE, user_id: int, symbols: list):
    """Send automatic price updates for subscribed coins with proactive alerts"""
    try:
        if not symbols:
            return
        
        messages = []
        alerts = []
        
        # Fetch all prices concurrently using helper function
        price_dict = await fetch_multiple_prices(symbols)
        
        for symbol in symbols:
            price_data = price_dict.get(symbol)
            if price_data:
                price = price_data["price"]
                change_24h = price_data.get("change_24h", 0)
                
                # Proactive alert: Check if significant price change occurred
                if symbol in last_prices:
                    last_price = last_prices[symbol]
                    price_change = abs((price - last_price) / last_price * 100) if last_price > 0 else 0
                    if price_change >= PROACTIVE_ALERT_THRESHOLD:
                        direction = "📈 SURGE" if price > last_price else "📉 DROP"
                        alerts.append(f"{direction}: *{symbol.upper()}* changed *{price_change:.2f}%* in short time!")
                
                # Update last price
                last_prices[symbol] = price
                
                # Format message using helper function
                symbol_escaped = symbol.upper().replace('-', '\\-').replace('.', '\\.')
                msg = (f"💰 *{symbol_escaped} Price Update*\n\n"
                       f"Price: *${price:,.2f}*\n"
                       f"24h Change: {format_price_change(change_24h)['emoji']} *{format_price_change(change_24h)['sign']}{change_24h:.2f}%*")
                messages.append(msg)
        
        # Send proactive alerts first if any
        if alerts:
            alert_msg = "🚨 *Proactive Alert\\!*\n\n" + "\n".join(alerts)
            try:
                await context.bot.send_message(
                    chat_id=user_id,
                    text=alert_msg,
                    parse_mode="MarkdownV2"
                )
            except Exception as e:
                logger.error(f"Error sending proactive alert: {e}")
        
        # Send regular updates
        if messages:
            combined_msg = "🔄 *Auto Price Update*\n\n" + "\n\n".join(messages)
            await context.bot.send_message(
                chat_id=user_id,
                text=combined_msg,
                parse_mode="MarkdownV2"
            )
            logger.info(f"Sent auto price update to user {user_id} for {len(symbols)} coins")
    except Exception as e:
        logger.error(f"Error sending auto price update to user {user_id}: {e}")

async def send_auto_signal_update(context: ContextTypes.DEFAULT_TYPE, user_id: int, symbols: list):
    """Send automatic signal updates for subscribed coins"""
    try:
        if not symbols:
            return
        
        messages = []
        for symbol in symbols:
            signal_text = await generate_signal(symbol)
            if signal_text and not signal_text.startswith("⚠️"):
                symbol_escaped = symbol.upper().replace('-', '\\-').replace('.', '\\.')
                msg = f"📊 *{symbol_escaped} Signal Update:*\n\n{signal_text}"
                messages.append(msg)
        
        if messages:
            combined_msg = "🔄 *Auto Signal Update*\n\n" + "\n\n".join(messages)
            await context.bot.send_message(
                chat_id=user_id,
                text=combined_msg,
                parse_mode="MarkdownV2"
            )
            logger.info(f"Sent auto signal update to user {user_id} for {len(symbols)} coins")
    except Exception as e:
        logger.error(f"Error sending auto signal update to user {user_id}: {e}")

async def auto_price_job(context: ContextTypes.DEFAULT_TYPE):
    """Job that sends automatic price updates to all subscribed users"""
    try:
        for user_id, sub_data in user_subscriptions.items():
            if sub_data.get('price_enabled', False) and sub_data.get('price_coins'):
                await send_auto_price_update(context, user_id, sub_data['price_coins'])
    except Exception as e:
        logger.error(f"Error in auto_price_job: {e}")

async def auto_signal_job(context: ContextTypes.DEFAULT_TYPE):
    """Job that sends automatic signal updates to all subscribed users"""
    try:
        for user_id, sub_data in user_subscriptions.items():
            if sub_data.get('signal_enabled', False) and sub_data.get('signal_coins'):
                await send_auto_signal_update(context, user_id, sub_data['signal_coins'])
    except Exception as e:
        logger.error(f"Error in auto_signal_job: {e}")

# === AUTO UPDATE COMMANDS ===

async def autoprice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Command to enable/disable and manage auto price updates"""
    try:
        user_id = update.effective_user.id
        
        # Initialize user subscription if not exists
        if user_id not in user_subscriptions:
            user_subscriptions[user_id] = {
                'price_coins': [],
                'signal_coins': [],
                'price_enabled': False,
                'signal_enabled': False
            }
        
        sub_data = user_subscriptions[user_id]
        
        if not context.args:
            # Show current status and coin selection menu
            status = "✅ Enabled" if sub_data['price_enabled'] else "❌ Disabled"
            coins_str = ", ".join([c.upper() for c in sub_data['price_coins']]) if sub_data['price_coins'] else "None"
            
            keyboard = []
            row = []
            for i, symbol in enumerate(['btc', 'eth', 'bnb', 'sol', 'ada', 'matic', 'dot', 'avax', 'link', 'ltc', 'xrp', 'doge']):
                if i % 3 == 0 and i > 0:
                    keyboard.append(row)
                    row = []
                checked = "✅" if symbol in sub_data['price_coins'] else ""
                row.append(InlineKeyboardButton(f"{checked} {symbol.upper()}", callback_data=f"autoprice_toggle_{symbol}"))
            if row:
                keyboard.append(row)
            keyboard.append([InlineKeyboardButton("✅ Enable Auto Price", callback_data="autoprice_enable")])
            keyboard.append([InlineKeyboardButton("❌ Disable Auto Price", callback_data="autoprice_disable")])
            keyboard.append([InlineKeyboardButton("⬅️ Back", callback_data="back_home")])
            
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            # Escape special characters for MarkdownV2
            coins_str_escaped = coins_str.replace('-', '\\-').replace('.', '\\.').replace('(', '\\(').replace(')', '\\)')
            status_escaped = status.replace('✅', '✅').replace('❌', '❌')
            
            await update.message.reply_text(
                f"💰 *Auto Price Updates*\\n\\n"
                f"Status: {status_escaped}\\n"
                f"Selected coins: {coins_str_escaped}\\n"
                f"Update interval: Every {AUTO_PRICE_INTERVAL // 60} minutes\\n\\n"
                f"Select coins to receive automatic price updates:",
                parse_mode="MarkdownV2",
                reply_markup=reply_markup
            )
        else:
            await update.message.reply_text("Use /autoprice to manage auto price updates.")
    except Exception as e:
        logger.error(f"Error in autoprice command: {e}")
        await update.message.reply_text("⚠️ An error occurred. Please try again.")


async def jsonprice_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/jsonprice [symbols] - Return prices as JSON for given comma-separated symbols or args."""
    try:
        # Parse symbols from args; allow comma-separated single arg or multiple args
        if not context.args:
            symbols = ['btc', 'eth', 'bnb']
        else:
            raw = " ".join(context.args)
            symbols = [s.strip().lower() for s in raw.replace(';', ',').split(',') if s.strip()]

        price_dict = await fetch_multiple_prices(symbols)

        out = {}
        for s, v in price_dict.items():
            if not v:
                out[s] = None
            else:
                out[s] = {"price": float(v.get('price')), "change_24h": float(v.get('change_24h', 0))}

        text = json.dumps(out, indent=2)
        await update.message.reply_text(text)
    except Exception as e:
        logger.error(f"Error in jsonprice_command: {e}")
        await update.message.reply_text("⚠️ Unable to fetch prices as JSON right now.")


async def jsonsignal_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/jsonsignal [symbols] - Return signal analysis as JSON for given symbols."""
    try:
        if not context.args:
            symbols = ['btc', 'eth', 'bnb']
        else:
            raw = " ".join(context.args)
            symbols = [s.strip().lower() for s in raw.replace(';', ',').split(',') if s.strip()]

        tasks = [generate_signal_json(s) for s in symbols]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        out = {}
        for sym, res in zip(symbols, results):
            if isinstance(res, Exception) or res is None:
                out[sym] = None
            else:
                out[sym] = res

        text = json.dumps(out, indent=2)
        await update.message.reply_text(text)
    except Exception as e:
        logger.error(f"Error in jsonsignal_command: {e}")
        await update.message.reply_text("⚠️ Unable to fetch signals as JSON right now.")

async def autosignal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Command to enable/disable and manage auto signal updates"""
    try:
        user_id = update.effective_user.id
        
        # Initialize user subscription if not exists
        if user_id not in user_subscriptions:
            user_subscriptions[user_id] = {
                'price_coins': [],
                'signal_coins': [],
                'price_enabled': False,
                'signal_enabled': False
            }
        
        sub_data = user_subscriptions[user_id]
        
        if not context.args:
            # Show current status and coin selection menu
            status = "✅ Enabled" if sub_data['signal_enabled'] else "❌ Disabled"
            coins_str = ", ".join([c.upper() for c in sub_data['signal_coins']]) if sub_data['signal_coins'] else "None"
            
            keyboard = []
            row = []
            for i, symbol in enumerate(['btc', 'eth', 'bnb', 'sol', 'ada', 'matic', 'dot', 'avax', 'link', 'ltc', 'xrp', 'doge']):
                if i % 3 == 0 and i > 0:
                    keyboard.append(row)
                    row = []
                checked = "✅" if symbol in sub_data['signal_coins'] else ""
                row.append(InlineKeyboardButton(f"{checked} {symbol.upper()}", callback_data=f"autosignal_toggle_{symbol}"))
            if row:
                keyboard.append(row)
            keyboard.append([InlineKeyboardButton("✅ Enable Auto Signal", callback_data="autosignal_enable")])
            keyboard.append([InlineKeyboardButton("❌ Disable Auto Signal", callback_data="autosignal_disable")])
            keyboard.append([InlineKeyboardButton("⬅️ Back", callback_data="back_home")])
            
            reply_markup = InlineKeyboardMarkup(keyboard)
            
            # Escape special characters for MarkdownV2
            coins_str_escaped = coins_str.replace('-', '\\-').replace('.', '\\.').replace('(', '\\(').replace(')', '\\)')
            status_escaped = status.replace('✅', '✅').replace('❌', '❌')
            
            await update.message.reply_text(
                f"📈 *Auto Signal Updates*\\n\\n"
                f"Status: {status_escaped}\\n"
                f"Selected coins: {coins_str_escaped}\\n"
                f"Update interval: Every {AUTO_SIGNAL_INTERVAL // 60} minutes\\n\\n"
                f"Select coins to receive automatic signal updates:",
                parse_mode="MarkdownV2",
                reply_markup=reply_markup
            )
        else:
            await update.message.reply_text("Use /autosignal to manage auto signal updates.")
    except Exception as e:
        logger.error(f"Error in autosignal command: {e}")
        await update.message.reply_text("⚠️ An error occurred. Please try again.")

# === SUBSCRIBE ===

async def subscribe(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        await query.answer()
        msg = (
            "💎 *VIP Subscription*\\n\\n"
            "Get access to:\\n"
            "✅ All coins & indicators\\n"
            "✅ Daily premium alerts\\n"
            "✅ 24/7 updates\\n\\n"
            "💰 *Price:* $10/month \\(USDT or Mobile Money\\)\\n\\n"
            "To subscribe, contact admin: @NGWAsmith"
        )
        await query.edit_message_text(msg, parse_mode="MarkdownV2")
    except Exception as e:
        logger.error(f"Error in subscribe: {e}")
        await query.answer("An error occurred", show_alert=True)

# === NAVIGATION ===

async def handle_buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        query = update.callback_query
        data = query.data
        user_id = update.effective_user.id

        if data == "price_menu":
            await price_menu(update, context)
        elif data.startswith("price_"):
            await show_price(update, context, data.split("_")[1])
        elif data == "signal_menu":
            await signal_menu(update, context)
        elif data.startswith("signal_"):
            await show_signal(update, context, data.split("_")[1])
        elif data == "news":
            await show_news(update, context)
        elif data == "subscribe":
            await subscribe(update, context)
        elif data.startswith("autoprice_toggle_"):
            # Toggle coin for auto price updates
            symbol = data.split("_")[-1]
            if user_id not in user_subscriptions:
                user_subscriptions[user_id] = {
                    'price_coins': [],
                    'signal_coins': [],
                    'price_enabled': False,
                    'signal_enabled': False
                }
            
            if symbol in user_subscriptions[user_id]['price_coins']:
                user_subscriptions[user_id]['price_coins'].remove(symbol)
                await query.answer(f"Removed {symbol.upper()} from auto price updates")
            else:
                user_subscriptions[user_id]['price_coins'].append(symbol)
                await query.answer(f"Added {symbol.upper()} to auto price updates")
            
            # Refresh the menu
            sub_data = user_subscriptions[user_id]
            coins_str = ", ".join([c.upper() for c in sub_data['price_coins']]) if sub_data['price_coins'] else "None"
            status = "✅ Enabled" if sub_data['price_enabled'] else "❌ Disabled"
            
            keyboard = []
            row = []
            for i, sym in enumerate(['btc', 'eth', 'bnb', 'sol', 'ada', 'matic', 'dot', 'avax', 'link', 'ltc', 'xrp', 'doge']):
                if i % 3 == 0 and i > 0:
                    keyboard.append(row)
                    row = []
                checked = "✅" if sym in sub_data['price_coins'] else ""
                row.append(InlineKeyboardButton(f"{checked} {sym.upper()}", callback_data=f"autoprice_toggle_{sym}"))
            if row:
                keyboard.append(row)
            keyboard.append([InlineKeyboardButton("✅ Enable Auto Price", callback_data="autoprice_enable")])
            keyboard.append([InlineKeyboardButton("❌ Disable Auto Price", callback_data="autoprice_disable")])
            keyboard.append([InlineKeyboardButton("⬅️ Back", callback_data="back_home")])
            
            reply_markup = InlineKeyboardMarkup(keyboard)
            # Escape special characters for MarkdownV2
            coins_str_escaped = coins_str.replace('-', '\\-').replace('.', '\\.').replace('(', '\\(').replace(')', '\\)')
            await query.edit_message_text(
                f"💰 *Auto Price Updates*\\n\\n"
                f"Status: {status}\\n"
                f"Selected coins: {coins_str_escaped}\\n"
                f"Update interval: Every {AUTO_PRICE_INTERVAL // 60} minutes\\n\\n"
                f"Select coins to receive automatic price updates:",
                parse_mode="MarkdownV2",
                reply_markup=reply_markup
            )
        elif data == "autoprice_enable":
            if user_id not in user_subscriptions:
                user_subscriptions[user_id] = {
                    'price_coins': [],
                    'signal_coins': [],
                    'price_enabled': False,
                    'signal_enabled': False
                }
            
            if user_subscriptions[user_id]['price_coins']:
                user_subscriptions[user_id]['price_enabled'] = True
                await query.answer("✅ Auto price updates enabled!", show_alert=True)
                
                # Refresh menu
                sub_data = user_subscriptions[user_id]
                coins_str = ", ".join([c.upper() for c in sub_data['price_coins']])
                status = "✅ Enabled"
                
                keyboard = []
                row = []
                for i, sym in enumerate(['btc', 'eth', 'bnb', 'sol', 'ada', 'matic', 'dot', 'avax', 'link', 'ltc', 'xrp', 'doge']):
                    if i % 3 == 0 and i > 0:
                        keyboard.append(row)
                        row = []
                    checked = "✅" if sym in sub_data['price_coins'] else ""
                    row.append(InlineKeyboardButton(f"{checked} {sym.upper()}", callback_data=f"autoprice_toggle_{sym}"))
                if row:
                    keyboard.append(row)
                keyboard.append([InlineKeyboardButton("✅ Enable Auto Price", callback_data="autoprice_enable")])
                keyboard.append([InlineKeyboardButton("❌ Disable Auto Price", callback_data="autoprice_disable")])
                keyboard.append([InlineKeyboardButton("⬅️ Back", callback_data="back_home")])
                
                reply_markup = InlineKeyboardMarkup(keyboard)
                # Escape special characters for MarkdownV2
                coins_str_escaped = coins_str.replace('-', '\\-').replace('.', '\\.').replace('(', '\\(').replace(')', '\\)')
                await query.edit_message_text(
                    f"💰 *Auto Price Updates*\\n\\n"
                    f"Status: {status}\\n"
                    f"Selected coins: {coins_str_escaped}\\n"
                    f"Update interval: Every {AUTO_PRICE_INTERVAL // 60} minutes\\n\\n"
                    f"Select coins to receive automatic price updates:",
                    parse_mode="MarkdownV2",
                    reply_markup=reply_markup
                )
            else:
                await query.answer("⚠️ Please select at least one coin first!", show_alert=True)
        elif data == "autoprice_disable":
            if user_id in user_subscriptions:
                user_subscriptions[user_id]['price_enabled'] = False
                await query.answer("❌ Auto price updates disabled!", show_alert=True)
                
                # Refresh menu
                sub_data = user_subscriptions[user_id]
                coins_str = ", ".join([c.upper() for c in sub_data['price_coins']]) if sub_data['price_coins'] else "None"
                status = "❌ Disabled"
                
                keyboard = []
                row = []
                for i, sym in enumerate(['btc', 'eth', 'bnb', 'sol', 'ada', 'matic', 'dot', 'avax', 'link', 'ltc', 'xrp', 'doge']):
                    if i % 3 == 0 and i > 0:
                        keyboard.append(row)
                        row = []
                    checked = "✅" if sym in sub_data['price_coins'] else ""
                    row.append(InlineKeyboardButton(f"{checked} {sym.upper()}", callback_data=f"autoprice_toggle_{sym}"))
                if row:
                    keyboard.append(row)
                keyboard.append([InlineKeyboardButton("✅ Enable Auto Price", callback_data="autoprice_enable")])
                keyboard.append([InlineKeyboardButton("❌ Disable Auto Price", callback_data="autoprice_disable")])
                keyboard.append([InlineKeyboardButton("⬅️ Back", callback_data="back_home")])
                
                reply_markup = InlineKeyboardMarkup(keyboard)
                # Escape special characters for MarkdownV2
                coins_str_escaped = coins_str.replace('-', '\\-').replace('.', '\\.').replace('(', '\\(').replace(')', '\\)')
                await query.edit_message_text(
                    f"💰 *Auto Price Updates*\\n\\n"
                    f"Status: {status}\\n"
                    f"Selected coins: {coins_str_escaped}\\n"
                    f"Update interval: Every {AUTO_PRICE_INTERVAL // 60} minutes\\n\\n"
                    f"Select coins to receive automatic price updates:",
                    parse_mode="MarkdownV2",
                    reply_markup=reply_markup
                )
        elif data.startswith("autosignal_toggle_"):
            # Toggle coin for auto signal updates
            symbol = data.split("_")[-1]
            if user_id not in user_subscriptions:
                user_subscriptions[user_id] = {
                    'price_coins': [],
                    'signal_coins': [],
                    'price_enabled': False,
                    'signal_enabled': False
                }
            
            if symbol in user_subscriptions[user_id]['signal_coins']:
                user_subscriptions[user_id]['signal_coins'].remove(symbol)
                await query.answer(f"Removed {symbol.upper()} from auto signal updates")
            else:
                user_subscriptions[user_id]['signal_coins'].append(symbol)
                await query.answer(f"Added {symbol.upper()} to auto signal updates")
            
            # Refresh the menu
            sub_data = user_subscriptions[user_id]
            coins_str = ", ".join([c.upper() for c in sub_data['signal_coins']]) if sub_data['signal_coins'] else "None"
            status = "✅ Enabled" if sub_data['signal_enabled'] else "❌ Disabled"
            
            keyboard = []
            row = []
            for i, sym in enumerate(['btc', 'eth', 'bnb', 'sol', 'ada', 'matic', 'dot', 'avax', 'link', 'ltc', 'xrp', 'doge']):
                if i % 3 == 0 and i > 0:
                    keyboard.append(row)
                    row = []
                checked = "✅" if sym in sub_data['signal_coins'] else ""
                row.append(InlineKeyboardButton(f"{checked} {sym.upper()}", callback_data=f"autosignal_toggle_{sym}"))
            if row:
                keyboard.append(row)
            keyboard.append([InlineKeyboardButton("✅ Enable Auto Signal", callback_data="autosignal_enable")])
            keyboard.append([InlineKeyboardButton("❌ Disable Auto Signal", callback_data="autosignal_disable")])
            keyboard.append([InlineKeyboardButton("⬅️ Back", callback_data="back_home")])
            
            reply_markup = InlineKeyboardMarkup(keyboard)
            # Escape special characters for MarkdownV2
            coins_str_escaped = coins_str.replace('-', '\\-').replace('.', '\\.').replace('(', '\\(').replace(')', '\\)')
            await query.edit_message_text(
                f"📈 *Auto Signal Updates*\\n\\n"
                f"Status: {status}\\n"
                f"Selected coins: {coins_str_escaped}\\n"
                f"Update interval: Every {AUTO_SIGNAL_INTERVAL // 60} minutes\\n\\n"
                f"Select coins to receive automatic signal updates:",
                parse_mode="MarkdownV2",
                reply_markup=reply_markup
            )
        elif data == "autosignal_enable":
            if user_id not in user_subscriptions:
                user_subscriptions[user_id] = {
                    'price_coins': [],
                    'signal_coins': [],
                    'price_enabled': False,
                    'signal_enabled': False
                }
            
            if user_subscriptions[user_id]['signal_coins']:
                user_subscriptions[user_id]['signal_enabled'] = True
                await query.answer("✅ Auto signal updates enabled!", show_alert=True)
                
                # Refresh menu
                sub_data = user_subscriptions[user_id]
                coins_str = ", ".join([c.upper() for c in sub_data['signal_coins']])
                status = "✅ Enabled"
                
                keyboard = []
                row = []
                for i, sym in enumerate(['btc', 'eth', 'bnb', 'sol', 'ada', 'matic', 'dot', 'avax', 'link', 'ltc', 'xrp', 'doge']):
                    if i % 3 == 0 and i > 0:
                        keyboard.append(row)
                        row = []
                    checked = "✅" if sym in sub_data['signal_coins'] else ""
                    row.append(InlineKeyboardButton(f"{checked} {sym.upper()}", callback_data=f"autosignal_toggle_{sym}"))
                if row:
                    keyboard.append(row)
                keyboard.append([InlineKeyboardButton("✅ Enable Auto Signal", callback_data="autosignal_enable")])
                keyboard.append([InlineKeyboardButton("❌ Disable Auto Signal", callback_data="autosignal_disable")])
                keyboard.append([InlineKeyboardButton("⬅️ Back", callback_data="back_home")])
                
                reply_markup = InlineKeyboardMarkup(keyboard)
                # Escape special characters for MarkdownV2
                coins_str_escaped = coins_str.replace('-', '\\-').replace('.', '\\.').replace('(', '\\(').replace(')', '\\)')
                await query.edit_message_text(
                    f"📈 *Auto Signal Updates*\\n\\n"
                    f"Status: {status}\\n"
                    f"Selected coins: {coins_str_escaped}\\n"
                    f"Update interval: Every {AUTO_SIGNAL_INTERVAL // 60} minutes\\n\\n"
                    f"Select coins to receive automatic signal updates:",
                    parse_mode="MarkdownV2",
                    reply_markup=reply_markup
                )
            else:
                await query.answer("⚠️ Please select at least one coin first!", show_alert=True)
        elif data == "autosignal_disable":
            if user_id in user_subscriptions:
                user_subscriptions[user_id]['signal_enabled'] = False
                await query.answer("❌ Auto signal updates disabled!", show_alert=True)
                
                # Refresh menu
                sub_data = user_subscriptions[user_id]
                coins_str = ", ".join([c.upper() for c in sub_data['signal_coins']]) if sub_data['signal_coins'] else "None"
                status = "❌ Disabled"
                
                keyboard = []
                row = []
                for i, sym in enumerate(['btc', 'eth', 'bnb', 'sol', 'ada', 'matic', 'dot', 'avax', 'link', 'ltc', 'xrp', 'doge']):
                    if i % 3 == 0 and i > 0:
                        keyboard.append(row)
                        row = []
                    checked = "✅" if sym in sub_data['signal_coins'] else ""
                    row.append(InlineKeyboardButton(f"{checked} {sym.upper()}", callback_data=f"autosignal_toggle_{sym}"))
                if row:
                    keyboard.append(row)
                keyboard.append([InlineKeyboardButton("✅ Enable Auto Signal", callback_data="autosignal_enable")])
                keyboard.append([InlineKeyboardButton("❌ Disable Auto Signal", callback_data="autosignal_disable")])
                keyboard.append([InlineKeyboardButton("⬅️ Back", callback_data="back_home")])
                
                reply_markup = InlineKeyboardMarkup(keyboard)
                # Escape special characters for MarkdownV2
                coins_str_escaped = coins_str.replace('-', '\\-').replace('.', '\\.').replace('(', '\\(').replace(')', '\\)')
                await query.edit_message_text(
                    f"📈 *Auto Signal Updates*\\n\\n"
                    f"Status: {status}\\n"
                    f"Selected coins: {coins_str_escaped}\\n"
                    f"Update interval: Every {AUTO_SIGNAL_INTERVAL // 60} minutes\\n\\n"
                    f"Select coins to receive automatic signal updates:",
                    parse_mode="MarkdownV2",
                    reply_markup=reply_markup
                )
        elif data == "back_home":
            # Return to home menu
            await query.answer()
            keyboard = [
                [InlineKeyboardButton("💰 Price", callback_data="price_menu")],
                [InlineKeyboardButton("📈 Trading Signal", callback_data="signal_menu")],
                [InlineKeyboardButton("📰 Crypto News", callback_data="news")],
                [InlineKeyboardButton("💎 Subscribe (VIP)", callback_data="subscribe")],
            ]
            reply_markup = InlineKeyboardMarkup(keyboard)
            await query.edit_message_text(
                "👋 *Welcome to CryptoPulse Bot\\!*\\n\\n"
                "Get live prices, signals, and crypto news\\.\\n"
                "✨ *New:* Auto price & signal updates\\!\\n"
                "Use /autoprice and /autosignal to enable\\.\\n\\n"
                "_Tap a button below to continue:_",
                parse_mode="MarkdownV2",
                reply_markup=reply_markup
            )
    except Exception as e:
        logger.error(f"Error in handle_buttons: {e}")
        try:
            await query.answer("An error occurred", show_alert=True)
        except:
            pass

# === MAIN ===

def main():
    app = None
    try:
        # Create application with proper configuration
        app = Application.builder().token(TELEGRAM_TOKEN).build()
        app.add_handler(CommandHandler("start", start))
        app.add_handler(CommandHandler("autoprice", autoprice))
        app.add_handler(CommandHandler("autosignal", autosignal))
        app.add_handler(CommandHandler("jsonprice", jsonprice_command))
        app.add_handler(CommandHandler("jsonsignal", jsonsignal_command))
        app.add_handler(CallbackQueryHandler(handle_buttons))
        
        # Initialize job queue for auto updates
        job_queue = app.job_queue
        if job_queue:
            # Schedule automatic price updates every AUTO_PRICE_INTERVAL seconds
            job_queue.run_repeating(
                auto_price_job,
                interval=AUTO_PRICE_INTERVAL,
                first=10  # Start after 10 seconds
            )
            
            # Schedule automatic signal updates every AUTO_SIGNAL_INTERVAL seconds
            job_queue.run_repeating(
                auto_signal_job,
                interval=AUTO_SIGNAL_INTERVAL,
                first=10  # Start after 10 seconds
            )
            
            logger.info(f"Scheduled auto price updates every {AUTO_PRICE_INTERVAL}s")
            logger.info(f"Scheduled auto signal updates every {AUTO_SIGNAL_INTERVAL}s")
        
        # Signal handler for graceful shutdown
        def signal_handler(sig, frame):
            logger.info("Shutting down gracefully...")
            print("\nShutting down gracefully...")
            if app:
                try:
                    if app.job_queue:
                        app.job_queue.stop()
                    app.stop()
                except:
                    pass
            sys.exit(0)
        
        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)
        
        logger.info("🤖 CryptoPulse Bot is starting...")
        print("🤖 CryptoPulse Bot is running in FAST MODE...")
        print("⚡ Instant button responses enabled")
        print("📊 Auto price updates: Every 1 minute")
        print("📈 Auto signal updates: Every 2 minutes")
        print("🚨 Proactive alerts: Enabled (3% price change threshold)")
        print("Press Ctrl+C to stop the bot")
        print()
        
        # Use drop_pending_updates to clear any pending updates
        try:
            app.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)
        except Exception as polling_error:
            logger.error(f"Polling error: {polling_error}")
            raise
        
    except KeyboardInterrupt:
        logger.info("Bot stopped by user")
        print("\nBot stopped by user")
        if app:
            try:
                app.stop()
            except:
                pass
    except Exception as e:
        logger.critical(f"Fatal error in main: {e}")
        print(f"Fatal error: {e}")
        if app:
            try:
                app.stop()
            except:
                pass
        sys.exit(1)

if __name__ == "__main__":
    main()
