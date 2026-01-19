import pandas as pd
from datetime import datetime
import pytz
import logging
from data_service import get_market_data

logger = logging.getLogger(__name__)

def calculate_atr(df, period=14):
    high_low = df['h'] - df['l']
    high_close = (df['h'] - df['c'].shift()).abs()
    low_close = (df['l'] - df['c'].shift()).abs()
    ranges = pd.concat([high_low, high_close, low_close], axis=1)
    true_range = ranges.max(axis=1)
    return true_range.rolling(period).mean()

def get_ny_time():
    utc_now = datetime.now(pytz.utc)
    ny_tz = pytz.timezone('America/New_York')
    return utc_now.astimezone(ny_tz)

from config import BOT_CONFIG

def find_orb_candle(df):
    if df.index.tz is None: df.index = df.index.tz_localize('UTC')
    df_ny = df.tz_convert('America/New_York')
    today_ny = get_ny_time().date()
    
    # Dynamic Strategy Time
    strat_time = BOT_CONFIG.get("strategy_time", "09:30")
    try:
        sh, sm = map(int, strat_time.split(":"))
    except:
        sh, sm = 9, 30 # Fallback
        
    orb_candidates = df_ny[(df_ny.index.date == today_ny) & (df_ny.index.hour == sh) & (df_ny.index.minute == sm)]
    if not orb_candidates.empty: return orb_candidates.iloc[0]
    return None

def detect_fvg(df, lookback=10, atr_threshold=0.3):
    """
    Detects Fair Value Gaps with QUALITY FILTER.
    Returns standard Python types (float, str) to avoid JSON serialization errors.
    """
    fvgs = []
    if len(df) < 3: return []
    
    # Safe slicing
    start_idx = -lookback - 1
    if abs(start_idx) > len(df): start_idx = -len(df)

    subset = df.iloc[start_idx:-1] 
    
    for i in range(len(subset) - 2):
        c1 = subset.iloc[i]
        c2 = subset.iloc[i+1] # The Displacement Candle
        c3 = subset.iloc[i+2]
        
        # Get ATR of the displacement candle (or 0 if NaN)
        current_atr = c2.get('atr', 0)
        if pd.isna(current_atr) or current_atr == 0:
            current_atr = 1.0 # Fallback
            
        min_gap_size = current_atr * atr_threshold

        # Bullish FVG: Gap between Candle 1 High and Candle 3 Low
        if c1.h < c3.l: 
            gap_size = c3.l - c1.h
            if gap_size >= min_gap_size:
                fvgs.append({
                    "type": "BULL", 
                    "top": float(c3.l), 
                    "bottom": float(c1.h), 
                    "index": str(c2.name), # Convert timestamp/int index to string
                    "gap_size": float(gap_size),
                    "atr": float(current_atr)
                })
            
        # Bearish FVG: Gap between Candle 1 Low and Candle 3 High
        if c1.l > c3.h: 
            gap_size = c1.l - c3.h
            if gap_size >= min_gap_size:
                fvgs.append({
                    "type": "BEAR", 
                    "top": float(c1.l), 
                    "bottom": float(c3.h), 
                    "index": str(c2.name),
                    "gap_size": float(gap_size),
                    "atr": float(current_atr)
                })
            
    return fvgs

def check_engulfing(current, previous, direction):
    if direction == "LONG": return (previous.c < previous.o) and (current.c > current.o) and (current.c > previous.o)
    elif direction == "SHORT": return (previous.c > previous.o) and (current.c < current.o) and (current.c < previous.o)
    return False

def format_candles_for_ai(df):
    formatted = []
    for i, (idx, row) in enumerate(df.iterrows()):
        c = "GRN" if row.c >= row.o else "RED"
        rng = row.h - row.l
        atr_str = f" ATR={row.atr:.2f}" if 'atr' in row else ""
        formatted.append(f"{i}: O={row.o:.2f} H={row.h:.2f} L={row.l:.2f} C={row.c:.2f} Rng={rng:.2f} {c}{atr_str}")
    return "\n".join(formatted)

async def analyze_market_structure(ticker, timeframe):
    try:
        df = await get_market_data(ticker, timeframe)
        if df is None: return False, {"status": "NO_DATA", "ticker": ticker}
        
        # Calculate ATR First for FVG filtering
        df['atr'] = calculate_atr(df)
        
        orb_candle = find_orb_candle(df)
        if orb_candle is None: return False, {"status": "WAITING_FOR_OPEN", "ticker": ticker, "time": get_ny_time().strftime('%H:%M EST')}
        
        orb_high, orb_low = orb_candle.h, orb_candle.l
        post_open_df = df[df.index > orb_candle.name]
        
        if post_open_df.empty: return False, {"status": "OPEN_JUST_HAPPENED", "range": f"{orb_high}-{orb_low}"}
        
        latest = post_open_df.iloc[-1]
        prev = post_open_df.iloc[-2] if len(post_open_df) > 1 else orb_candle
        
        direction = "NEUTRAL"
        if latest.c > orb_high: direction = "LONG"
        elif latest.c < orb_low: direction = "SHORT"
        else: return False, {"status": "INSIDE_RANGE", "price": latest.c, "range": f"{orb_low}-{orb_high}"}
        
        # Detect FVGs with ATR Filter
        fvgs = detect_fvg(df, atr_threshold=0.3)
        
        # Filter FVGs by Direction
        relevant_fvgs = [f for f in fvgs if (direction == "LONG" and f["type"] == "BULL") or (direction == "SHORT" and f["type"] == "BEAR")]
        
        if not relevant_fvgs: 
            return False, {"status": "BREAKOUT_WEAK_OR_NO_FVG", "direction": direction, "note": "Gaps may be too small (<0.3 ATR)"}
        
        valid_fvg = relevant_fvgs[-1] # Pick the latest valid & substantial FVG
        
        is_retest = False
        if direction == "LONG" and valid_fvg["type"] == "BULL":
            # Price dipped into FVG (Low <= Top of Gap)
            if prev.l <= valid_fvg["top"]: is_retest = True
        elif direction == "SHORT" and valid_fvg["type"] == "BEAR":
            # Price rallied into FVG (High >= Bottom of Gap)
            if prev.h >= valid_fvg["bottom"]: is_retest = True
            
        if not is_retest: return False, {"status": "WAITING_FOR_RETEST", "fvg": valid_fvg}
        
        is_engulfing = check_engulfing(latest, prev, direction)
        if is_engulfing:
            ctx = {"ticker": ticker, "action": direction, "price": latest.c, "orb_high": orb_high, "orb_low": orb_low, "fvg": valid_fvg, "candles_str": format_candles_for_ai(df.tail(15)), "df": df}
            return True, ctx
        return False, {"status": "WAITING_CONFIRMATION", "direction": direction}
    except Exception as e:
        logger.error(f"Analysis Error: {e}")
        return False, {"status": "ERROR", "msg": str(e)}
