import logging
import asyncio
import pandas as pd
import socket
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from telegram.error import Conflict, NetworkError
from config import BOT_CONFIG
from analysis import analyze_market_structure, detect_fvg
from ai_service import run_consensus
from telegram_bot import setup_bot_application, send_telegram, format_alert_message

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

async def market_scanner_loop():
    logger.info("🟢 Scanner Started")
    while True:
        if BOT_CONFIG["loop_enabled"]:
            try:
                is_setup, ctx = await analyze_market_structure(BOT_CONFIG["ticker"], BOT_CONFIG["timeframe"])
                if is_setup:
                    logger.info("⚠ Setup Detected! Consensus Running...")
                    score, votes = await run_consensus(ctx)
                    if score >= 75:
                        msg = format_alert_message(ctx['ticker'], ctx['action'], ctx['price'], score, votes, ctx.get('df'))
                        await send_telegram(msg)
                else:
                    logger.info(f"Scan: {ctx.get('status')} {ctx.get('time', '')}")
            except Exception as e: logger.error(f"Loop Error: {e}")
        await asyncio.sleep(BOT_CONFIG["loop_interval"])

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Network patch for Docker environments
    try: socket.gethostbyname("api.telegram.org")
    except Exception: pass

    tg_app = setup_bot_application()
    loop_task = asyncio.create_task(market_scanner_loop())
    
    if tg_app:
        try:
            await tg_app.initialize()
            await tg_app.start()
            # Start polling with explicit drop_pending_updates to flush old conflicts
            await tg_app.updater.start_polling(drop_pending_updates=True) 
            logger.info("✅ Telegram Bot Active")
        except Conflict:
            logger.warning("⚠ Telegram Conflict during startup. Disabling commands, but ALERTS will still work.")
        except NetworkError:
            logger.warning("⚠ Telegram Network Error. Retrying in background...")
        except Exception as e:
            logger.error(f"⚠ Telegram Init Failed: {e}")

    yield
    
    # Clean shutdown
    if tg_app:
        try:
            if tg_app.updater.running:
                await tg_app.updater.stop()
            if tg_app.running:
                await tg_app.stop()
            await tg_app.shutdown()
        except Exception as e:
            logger.error(f"Shutdown Error: {e}")
            
    loop_task.cancel()

app = FastAPI(lifespan=lifespan)

@app.post("/scan")
async def trigger_scan():
    logger.info("⏰ Scan Triggered")
    is_setup, ctx = await analyze_market_structure(BOT_CONFIG["ticker"], BOT_CONFIG["timeframe"])
    if is_setup:
        score, votes = await run_consensus(ctx)
        if score >= 75:
            msg = format_alert_message(ctx['ticker'], ctx['action'], ctx['price'], score, votes, ctx.get('df'))
            await send_telegram(msg)
            return {"status": "ALERT_SENT", "score": score}
        return {"status": "REJECTED", "score": score}
    return {"status": "NO_SETUP", "details": ctx}

@app.post("/test")
async def test_endpoint(request: Request):
    """Test endpoint with robust FVG calculation on mock data"""
    try:
        data = await request.json()
        formatted_rows = []
        candles_list = data.get("candles", []) if isinstance(data.get("candles"), list) else []
        for i, c in enumerate(candles_list[-15:]):
            rng = abs(c['h'] - c['l'])
            color = "GREEN" if c['c'] >= c['o'] else "RED"
            formatted_rows.append(f"Candle {i}: O={c['o']}, H={c['h']}, L={c['l']}, C={c['c']}, Rng={rng} ({color})")
        
        df_test = pd.DataFrame(candles_list) if candles_list else None
        
        real_fvg = "TEST_FVG"
        orb_h = data.get("orb_high", 0)
        orb_l = data.get("orb_low", 0)
        
        if df_test is not None and not df_test.empty:
            if df_test.index.name != 'timestamp' and 'timestamp' not in df_test.columns:
                 df_test.reset_index(inplace=True, drop=True)
            
            if orb_h == 0 and orb_l == 0:
                first_candle = df_test.iloc[0]
                orb_h = float(first_candle['h'])
                orb_l = float(first_candle['l'])

            fvgs = detect_fvg(df_test, lookback=10, atr_threshold=0.3)
            action = data.get("action", "LONG")
            relevant_fvgs = [f for f in fvgs if (action == "LONG" and f["type"] == "BULL") or (action == "SHORT" and f["type"] == "BEAR")]
            
            if relevant_fvgs:
                real_fvg = relevant_fvgs[-1]
            elif fvgs:
                 real_fvg = "NO_MATCHING_FVG_FOUND"

        ctx = {
            "ticker": data.get("ticker", "TEST"), 
            "action": data.get("action", "LONG"), 
            "price": data.get("price", 0), 
            "orb_high": orb_h, 
            "orb_low": orb_l, 
            "fvg": real_fvg, 
            "candles_str": "\n".join(formatted_rows), 
            "df": df_test
        }
        score, votes = await run_consensus(ctx)
        
        msg = format_alert_message(ctx['ticker'], ctx['action'], ctx['price'], score, votes, ctx.get('df'))
        await send_telegram(msg)
        return {"status": "success", "score": score, "Telegram_Message_Preview": msg, "details": votes, "detected_fvg": real_fvg}
    except Exception as e: 
        logger.error(f"Test Error: {e}")
        return {"error": str(e)}

@app.get("/")
def home(): return {"status": "Online", "mode": "Modular SMC"}
