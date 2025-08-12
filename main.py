
import os
import asyncio
import csv
from datetime import datetime
import random
import traceback

from tradingview_ta import TA_Handler, Interval
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, CallbackQueryHandler

# --- конфигурация из переменных окружения ---
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN")
CHAT_ID = os.environ.get("CHAT_ID")  # строка или число
PROB_THRESHOLD = int(os.environ.get("PROB_THRESHOLD", "90"))
POLL_INTERVAL = int(os.environ.get("POLL_INTERVAL", "300"))  # в секундах
LOG_DIR = os.environ.get("LOG_DIR", "/data")
if not os.path.exists(LOG_DIR):
    os.makedirs(LOG_DIR, exist_ok=True)

SIGNALS_CSV = os.path.join(LOG_DIR, "signals_log.csv")
TRADES_CSV = os.path.join(LOG_DIR, "trades_results.csv")

if TELEGRAM_TOKEN is None or CHAT_ID is None:
    print("ERROR: TELEGRAM_TOKEN и CHAT_ID должны быть заданы в переменных окружения.")
    raise SystemExit(1)

# --- пары для анализа (имя, symbol_for_TV, exchange) ---
PAIRS = [
    ("EUR/USD", "EURUSD", "FX_IDC"),
    ("GBP/USD", "GBPUSD", "FX_IDC"),
    ("USD/JPY", "USDJPY", "FX_IDC"),
    ("USD/CHF", "USDCHF", "FX_IDC"),
    ("AUD/USD", "AUDUSD", "FX_IDC"),
    ("USD/CAD", "USDCAD", "FX_IDC"),
    ("NZD/USD", "NZDUSD", "FX_IDC"),
    ("EUR/GBP", "EURGBP", "FX_IDC"),
]

# --- вспомогательные функции логирования ---
def ensure_csv(path, headers):
    if not os.path.exists(path):
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(headers)

ensure_csv(SIGNALS_CSV, ["timestamp","pair","direction","prob","price","reasons"])
ensure_csv(TRADES_CSV, ["timestamp","pair","direction","prob","price","result","user","note"])

def append_csv(path, row):
    with open(path, "a", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(row)

# --- TradingView fetch (blocking) ---
def tv_fetch_sync(symbol, exchange, interval=Interval.INTERVAL_1_MINUTE):
    handler = TA_Handler(symbol=symbol, screener="forex", exchange=exchange, interval=interval)
    a = handler.get_analysis()
    return a

# --- вычисление "вероятности" на основе анализа (простая эвристика) ---
def compute_score(analysis):
    # score в -1..+1, потом преобразуем в процент
    score = 0.0
    reasons = []
    try:
        sumrec = analysis.summary.get("RECOMMENDATION", "")
        if "BUY" in str(sumrec).upper():
            score += 0.3; reasons.append("TV summary BUY")
        elif "SELL" in str(sumrec).upper():
            score -= 0.3; reasons.append("TV summary SELL")
        ind = analysis.indicators
        # RSI
        rsi = None
        for k in ("RSI","RSI(14)","RSI14"):
            if k in ind:
                try:
                    rsi = float(ind[k]); break
                except: pass
        if rsi is not None:
            if rsi < 30:
                score += 0.25; reasons.append(f"RSI {rsi:.0f} <30")
            elif rsi > 70:
                score -= 0.25; reasons.append(f"RSI {rsi:.0f} >70")
        # MACD hist
        if "MACD.hist" in ind:
            try:
                macd = float(ind["MACD.hist"])
                if macd > 0:
                    score += 0.05; reasons.append("MACD hist >0")
                else:
                    score -= 0.05; reasons.append("MACD hist <0")
            except: pass
        # Stoch
        st = None
        for k in ("STOCH.K","STOCH","STOCH.K(14,3,3)"):
            if k in ind:
                try:
                    st = float(ind[k]); break
                except: pass
        if st is not None:
            if st < 20:
                score += 0.05; reasons.append("Stoch <20")
            elif st > 80:
                score -= 0.05; reasons.append("Stoch >80")
        # MA recommendation
        ma = None
        try:
            ma = analysis.moving_averages
            if isinstance(ma, dict):
                ma_rec = ma.get("RECOMMENDATION","")
                if "BUY" in str(ma_rec).upper():
                    score += 0.15; reasons.append("MAs BUY")
                elif "SELL" in str(ma_rec).upper():
                    score -= 0.15; reasons.append("MAs SELL")
        except: pass
    except Exception as e:
        reasons.append("compute_error")
    # clamp
    if score > 1: score = 1.0
    if score < -1: score = -1.0
    probability = int(round((score + 1.0) / 2.0 * 100))
    direction = "Покупка" if score > 0 else "Продажа"
    price = None
    try:
        price = analysis.indicators.get("close")
    except:
        price = None
    return {"prob": probability, "direction": direction, "reasons": reasons, "price": price, "score": score}

# --- Telegram handlers and app setup ---
async def on_button(update, context):
    try:
        q = update.callback_query
        await q.answer()
        data = q.data  # e.g. RESULT|WIN|EUR/USD|95
        parts = data.split("|")
        if len(parts) >= 4 and parts[0] == "RESULT":
            result = parts[1]
            pair = parts[2]
            prob = parts[3]
            user = update.effective_user.username or update.effective_user.id
            now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
            append_csv(TRADES_CSV, [now, pair, "", prob, "", result, user, ""])
            await q.edit_message_text(f"✅ {pair} отмечено: {result} (пользователь: {user})")
    except Exception as e:
        print("button handler error:", e)

# --- main analyzer loop (async) ---
async def analyzer_loop(app):
    bot = app.bot
    while True:
        try:
            candidates = []
            for name, symbol, exch in PAIRS:
                try:
                    # используем blocking fetch в отдельном потоке
                    analysis = await asyncio.to_thread(tv_fetch_sync, symbol, exch)
                    res = compute_score(analysis)
                    candidates.append({
                        "pair": name, "symbol": symbol, "exchange": exch,
                        "prob": res["prob"], "direction": res["direction"],
                        "reasons": res["reasons"], "price": res["price"], "score": res["score"]
                    })
                    await asyncio.sleep(0.6)  # маленькая пауза
                except Exception as e:
                    print("pair error", name, e)
                    await asyncio.sleep(0.6)

            if not candidates:
                print("No candidates this cycle.")
            else:
                best = max(candidates, key=lambda x: x["prob"])
                now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
                append_csv(SIGNALS_CSV, [now, best["pair"], best["direction"], best["prob"], best["price"], ";".join(best["reasons"])])
                print(f"[{now}] best {best['pair']} prob={best['prob']}% dir={best['direction']}")
                if best["prob"] >= PROB_THRESHOLD:
                    keyboard = [
                        [
                            InlineKeyboardButton("✅ WIN", callback_data=f"RESULT|WIN|{best['pair']}|{best['prob']}"),
                            InlineKeyboardButton("❌ LOSS", callback_data=f"RESULT|LOSS|{best['pair']}|{best['prob']}")
                        ]
                    ]
                    markup = InlineKeyboardMarkup(keyboard)
                    text = (
                        f"💹 *Сигнал:* {best['pair']}
"
                        f"⏱ *Таймфрейм:* 1 мин
"
                        f"{'📈' if best['direction']=='Покупка' else '📉'} *Рекомендация:* {best['direction']}
"
                        f"🎯 *Вероятность:* {best['prob']}%
"
                        f"ℹ️ *Подсказки:* {', '.join(best['reasons'])}
"
                        f"🕒 *UTC:* {now}"
                    )
                    try:
                        await bot.send_message(chat_id=CHAT_ID, text=text, parse_mode="Markdown", reply_markup=markup)
                        print("Signal sent to", CHAT_ID)
                    except Exception as e:
                        print("Telegram send error:", e)
                else:
                    print("Best below threshold; skip sending.")

        except Exception as e:
            print("Analyzer loop exception:", e)
            traceback.print_exc()
        await asyncio.sleep(POLL_INTERVAL)

# --- запуск приложения ---
async def main():
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CallbackQueryHandler(on_button))
    # старт бота (polling) и параллельно analyzer_loop
    await app.initialize()
    await app.start()
    # запускаем analyzer в фоне
    asyncio.create_task(analyzer_loop(app))
    print("Bot started, polling...")
    try:
        await app.updater.start_polling()
        # подождём бесконечно
        while True:
            await asyncio.sleep(3600)
    except asyncio.CancelledError:
        pass
    finally:
        await app.stop()
        await app.shutdown()

if __name__ == "__main__":
    asyncio.run(main())
