import logging
import pandas as pd
import ccxt.async_support as ccxt
from config import BOT_CONFIG

# CRITICAL: Do NOT import analysis or telegram_bot here. 
# This file must remain a leaf node to prevent circular imports.

logger = logging.getLogger(__name__)

async def fetch_from_exchange(exchange_id, ticker, timeframe):
    """Helper to try fetching from a specific exchange"""
    exchange_class = getattr(ccxt, exchange_id)
    exchange = exchange_class()
    try:
        await exchange.load_markets()
        
        # Symbol Mapping for Binance/Others
        target_ticker = ticker
        if exchange_id == 'binance' and '/USD' in ticker and '/USDT' not in ticker:
             if ticker.replace('USD', 'USDT') in exchange.symbols:
                 target_ticker = ticker.replace('USD', 'USDT')
        
        if target_ticker not in exchange.symbols:
             await exchange.close()
             return None, None

        ohlcv = await exchange.fetch_ohlcv(target_ticker, timeframe, limit=100)
        await exchange.close()
        
        if not ohlcv: return None, None
        
        df = pd.DataFrame(ohlcv, columns=['timestamp', 'o', 'h', 'l', 'c', 'v'])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms', utc=True)
        df.set_index('timestamp', inplace=True)
        return df, target_ticker
        
    except Exception as e:
        logger.warning(f"{exchange_id} fetch failed: {e}")
        await exchange.close()
        return None, None

import asyncio

async def search_exchange_safe(exchange_id, query):
    """Safe wrapper for parallel search"""
    results = []
    exchange = None
    try:
        exchange_class = getattr(ccxt, exchange_id)
        exchange = exchange_class()
        await exchange.load_markets()
        results = [f"{s} ({exchange_id.capitalize()})" for s in exchange.symbols if query.upper() in s]
    except Exception as e:
        logger.error(f"{exchange_id} Search Error: {e}")
    finally:
        if exchange: await exchange.close()
    return results

async def search_symbols(query):
    """Searches Kraken and Binance for tickers matching the query in PARALLEL"""
    tasks = [
        search_exchange_safe('kraken', query),
        search_exchange_safe('binance', query)
    ]
    results_lists = await asyncio.gather(*tasks)
    
    # Flatten results
    combined = []
    for r in results_lists: combined.extend(r)
    
    # Return top 20 unique matches sorted
    return sorted(list(set(combined)))[:20]

async def get_market_data(ticker, timeframe):
    """
    Fetches data with Multi-Exchange Fallback.
    Priority: 1. Kraken, 2. Binance
    """
    # 1. Try Kraken
    df, actual_ticker = await fetch_from_exchange('kraken', ticker, timeframe)
    if df is not None:
        if actual_ticker != ticker: BOT_CONFIG["ticker"] = actual_ticker
        return df

    logger.warning(f"Kraken failed for {ticker}. Trying Binance fallback...")

    # 2. Try Binance (Auto-Map USD -> USDT)
    binance_ticker = ticker.replace("/USD", "/USDT") if "/USD" in ticker else ticker
    df, actual_ticker = await fetch_from_exchange('binance', binance_ticker, timeframe)
    if df is not None:
        logger.info(f"✅ Found data on Binance: {actual_ticker}")
        BOT_CONFIG["ticker"] = actual_ticker 
        return df

    # 3. Last Resort Fallbacks for Gold
    if "XAU" in ticker or "PAXG" in ticker:
        logger.warning("Trying generic PAXG/USDT on Binance...")
        df, actual_ticker = await fetch_from_exchange('binance', 'PAXG/USDT', timeframe)
        if df is not None:
            BOT_CONFIG["ticker"] = actual_ticker
            return df

    logger.error(f"❌ All sources failed for {ticker}")
    return None
