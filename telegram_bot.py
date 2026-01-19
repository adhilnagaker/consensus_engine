import logging
import html
from telegram import Update, Bot
from telegram.ext import ApplicationBuilder, CommandHandler, ContextTypes
from telegram.error import BadRequest, Conflict, NetworkError
from config import TELEGRAM_TOKEN, TELEGRAM_CHAT_ID, BOT_CONFIG
from datetime import datetime
import pytz
from analysis import analyze_market_structure
from ai_service import run_consensus
# Import search function
from data_service import search_symbols

logger = logging.getLogger(__name__)

def get_current_time_str():
    """Returns current time in Jakarta (WIB) for display"""
    utc_now = datetime.now(pytz.utc)
    jakarta_tz = pytz.timezone('Asia/Jakarta')
    wib_now = utc_now.astimezone(jakarta_tz)
    return wib_now.strftime("[%d/%m/%Y %H:%M WIB]")

def format_alert_message(ticker, action, price, score, votes, df_subset=None):
    header = "Trading Advisor Adhil SMC AI Bot"
    
    sl, tp = 0.0, 0.0
    if score >= 75 and df_subset is not None and not df_subset.empty:
        try:
            last_5 = df_subset.tail(5)
            if action == "LONG":
                sl = last_5['l'].min()
                risk = price - sl
                if risk <= 0: risk = price * 0.005
                tp = price + (risk * BOT_CONFIG["risk_reward"])
            elif action == "SHORT":
                sl = last_5['h'].max()
                risk = sl - price
                if risk <= 0: risk = price * 0.005
                tp = price - (risk * BOT_CONFIG["risk_reward"])
        except Exception: pass

    # HTML Escaping
    logic_r = html.escape(str(votes['logic'].get('reason', 'None')))
    trend_r = html.escape(str(votes['trend'].get('reason', 'None')))
    pattern_r = html.escape(str(votes['pattern'].get('reason', 'None')))
    
    logic_v = html.escape(str(votes['logic'].get('vote', 'N/A')))
    trend_v = html.escape(str(votes['trend'].get('vote', 'N/A')))
    pattern_v = html.escape(str(votes['pattern'].get('vote', 'N/A')))

    if score >= 75:
        msg = (f"{header}\n🚨 <b>HIGH PROBABILITY SETUP DETECTED</b> 🚨\n\n"
               f"Symbol: {ticker}\nDirection: {action}\n"
               f"Entry: {price}\nStop Loss: {sl:.2f}\nTake Profit: {tp:.2f}\n\n"
               f"🧠 Score: {score}/100\n"
               f"• Logic: {logic_v} ({logic_r})\n"
               f"• Trend: {trend_v} ({trend_r})\n"
               f"• Pattern: {pattern_v} ({pattern_r})")
    else:
        msg = (f"{header}\n⛔ <b>TRADE REJECTED</b> ⛔\n"
               f"Symbol: {ticker}\nScore: {score}/100\n"
               f"Logic Said: {logic_r}\nTrend Said: {trend_r}\nPattern Said: {pattern_r}")
    return msg

async def send_telegram(text):
    clean_token = TELEGRAM_TOKEN.strip()
    if clean_token and TELEGRAM_CHAT_ID:
        try:
            bot = Bot(token=clean_token)
            await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=text, parse_mode="HTML")
        except BadRequest as e:
            logger.error(f"Telegram Formatting Error: {e}")
            try:
                bot = Bot(token=clean_token)
                await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=text, parse_mode=None)
            except Exception as e2:
                logger.error(f"Telegram Raw Fallback Failed: {e2}")
        except Exception as e: 
            logger.error(f"Telegram Fail: {e}")

# --- GLOBAL ERROR HANDLER ---
async def global_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    if isinstance(context.error, Conflict):
        logger.warning("🛑 Telegram Conflict detected. Stopping polling to prevent crash.")
        if context.application.updater.running:
            await context.application.updater.stop()
    elif isinstance(context.error, NetworkError):
        logger.warning("⚠ Telegram Network Error. Retrying...")
    else:
        logger.error(msg="Telegram Update Error:", exc_info=context.error)

# --- COMMAND HANDLERS ---
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = (
        "🤖 <b>CasperSMC Bot Online</b>\n\n"
        "<b>Commands:</b>\n"
        "/status - View current settings\n"
        "/check - Force manual scan\n"
        "/search [QUERY] - List available tickers (e.g. XAU)\n"
        "/ticker [SYM] - Change asset\n"
        "/settime [HH:MM] - Set strategy time (Input in WIB)\n"
        "/timeframe [5m/1h] - Change candle size\n"
        "/loop [on/off] - Toggle auto-scanner"
    )
    await update.message.reply_text(msg, parse_mode="HTML")

async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    time_str = get_current_time_str()
    status_msg = (
        f"📊 <b>System Status</b>\n"
        f"🕒 Time: {time_str}\n"
        f"• Ticker: <code>{BOT_CONFIG['ticker']}</code>\n"
        f"• Strategy Time (NY): <code>{BOT_CONFIG.get('strategy_time', '09:30')} EST</code>\n"
        f"• Timeframe: <code>{BOT_CONFIG['timeframe']}</code>\n"
        f"• Loop Enabled: <code>{BOT_CONFIG['loop_enabled']}</code>\n"
        f"• Loop Interval: <code>{BOT_CONFIG['loop_interval']}s</code>\n"
        f"• Risk/Reward: <code>1:{BOT_CONFIG['risk_reward']}</code>"
    )
    await update.message.reply_text(status_msg, parse_mode="HTML")

async def cmd_settime(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.args:
        try:
            t_input = context.args[0]
            # Timezone Logic
            jakarta_tz = pytz.timezone('Asia/Jakarta')
            ny_tz = pytz.timezone('America/New_York')
            
            # Create datetime from input (assuming today)
            now = datetime.now(jakarta_tz)
            dt_obj = datetime.strptime(t_input, '%H:%M')
            dt_jakarta = jakarta_tz.localize(datetime(now.year, now.month, now.day, dt_obj.hour, dt_obj.minute))
            
            # Convert to NY Time for Strategy
            dt_ny = dt_jakarta.astimezone(ny_tz)
            t_ny_str = dt_ny.strftime('%H:%M')
            
            BOT_CONFIG["strategy_time"] = t_ny_str
            
            await update.message.reply_text(
                f"✅ <b>Strategy Time Updated</b>\n"
                f"🇮🇩 You set: <b>{t_input} WIB</b>\n"
                f"🇺🇸 Bot uses: <b>{t_ny_str} EST</b>\n"
                f"The bot will scan for the breakout candle that occurs at {t_ny_str} New York time.",
                parse_mode="HTML"
            )
        except ValueError:
             await update.message.reply_text("❌ Invalid format. Please use HH:MM (e.g. 20:30)")
        except Exception as e:
             await update.message.reply_text(f"❌ Error: {e}")
    else:
        await update.message.reply_text("Usage: /settime [HH:MM] (in Jakarta Time)")

async def cmd_search(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /search [QUERY] (e.g. /search XAU)")
        return
    
    query = context.args[0]
    await update.message.reply_text(f"🔍 Searching exchanges for '{query}'...")
    
    try:
        matches = await search_symbols(query)
        if matches:
            # Format list
            msg = f"<b>Found {len(matches)} matches:</b>\n" + "\n".join([f"• <code>{m}</code>" for m in matches])
            if len(msg) > 4000: msg = msg[:4000] + "\n...(truncated)"
            await update.message.reply_text(msg, parse_mode="HTML")
        else:
            await update.message.reply_text("❌ No matches found on Kraken or Binance.")
    except Exception as e:
        await update.message.reply_text(f"❌ Search Error: {e}")

async def cmd_check(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"🔍 Analyzing {BOT_CONFIG['ticker']}...")
    try:
        is_setup, ctx = await analyze_market_structure(BOT_CONFIG["ticker"], BOT_CONFIG["timeframe"])
        if is_setup:
            await update.message.reply_text("⚠ Setup found! Querying AI Council...")
            score, votes = await run_consensus(ctx)
            msg = format_alert_message(ctx['ticker'], ctx['action'], ctx['price'], score, votes, ctx.get('df'))
            await send_telegram(msg)
        else:
            reason = ctx.get('status', 'Unknown')
            details = ctx.get('fvg', '') or ctx.get('range', '')
            time_msg = ctx.get('time', 'Unknown')
            await update.message.reply_text(f"📉 No Setup: {reason}\n{time_msg}\nDetails: {details}")
    except Exception as e:
        await update.message.reply_text(f"❌ Error: {str(e)}")

async def cmd_ticker(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.args:
        BOT_CONFIG["ticker"] = context.args[0].upper()
        await update.message.reply_text(f"✅ Ticker changed to: {BOT_CONFIG['ticker']}")
    else:
        await update.message.reply_text("Usage: /ticker [SYMBOL]")

async def cmd_loop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.args:
        state = context.args[0].lower()
        if state in ["on", "true", "yes"]:
            BOT_CONFIG["loop_enabled"] = True
            await update.message.reply_text("✅ Auto-Scanner: ON")
        elif state in ["off", "false", "no"]:
            BOT_CONFIG["loop_enabled"] = False
            await update.message.reply_text("🛑 Auto-Scanner: OFF")
    else:
        await update.message.reply_text(f"Loop is currently: {BOT_CONFIG['loop_enabled']}")

async def cmd_timeframe(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.args:
        tf = context.args[0].lower()
        BOT_CONFIG["timeframe"] = tf
        if 'm' in tf: BOT_CONFIG['loop_interval'] = int(tf.replace('m','')) * 60
        elif 'h' in tf: BOT_CONFIG['loop_interval'] = int(tf.replace('h','')) * 3600
        await update.message.reply_text(f"✅ Timeframe set to {tf}. Loop interval: {BOT_CONFIG['loop_interval']}s")
    else:
        await update.message.reply_text("Usage: /timeframe [5m/1h]")

def setup_bot_application():
    clean_token = TELEGRAM_TOKEN.strip().replace('\n', '').replace('\r', '')
    if not clean_token: return None
    app = ApplicationBuilder().token(clean_token).build()
    
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_start)) 
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("check", cmd_check))
    app.add_handler(CommandHandler("ticker", cmd_ticker))
    app.add_handler(CommandHandler("settime", cmd_settime))
    app.add_handler(CommandHandler("search", cmd_search))
    app.add_handler(CommandHandler("loop", cmd_loop))
    app.add_handler(CommandHandler("timeframe", cmd_timeframe))
    app.add_error_handler(global_error_handler)
    return app
