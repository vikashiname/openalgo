# 9_26_EMA_CROSS — Real-Time Alert System V1.0

## 1. Overview & Operational Scope

**9_26_EMA_CROSS** is a dedicated real-time alert system for the National Stock Exchange (NSE) National Futures & Options (NFO) segment. It continuously scans 31 liquid stock futures for bullish momentum opportunities based strictly on the certified V1.0 rules:

- **EMA 9/26 Bullish Crossover** on completed hourly candles.
- **MACD (12, 26, 9) Bullish Crossover** on completed hourly candles.
- **Confirmation Window:** Both events occur within a maximum separation of 2 completed candles in either sequence.
- **Institutional Volume Gate:** Prior completed candle $\text{RVOL} \ge 0.80$.
- **Macro Daily Regime Filter:** Latest completed daily close $> \text{Daily EMA 50}$.
- **Direction:** Long-only alerts.
- **Timeframe:** Strictly 1-Hour completed candles (`1h`).

> [!CAUTION]
> **STRICT SAFETY & EXECUTION RESTRICTIONS**
> This is strictly an **alert-only** notification system.
> - **NO** broker integration.
> - **NO** Dhan API order placement.
> - **NO** live orders or paper order execution engine.
> - **NO** automated entry, exit, or position management.
> - A hard execution lock enforces zero order routing capability.

---

## 2. Notification Channels

The system supports three delivery channels configured in `alert_config.json`:

1. **Telegram Bot (Primary):** HTML-formatted rich alert message delivered to your personal or group Telegram chat with retry backoff.
2. **macOS Desktop Notifications:** Instant desktop pop-up alerts with audio chime via native `osascript`.
3. **Console / Strategy Log:** Structured output displayed in terminal and logged to `9_26_ema_cross.log`.

---

## 3. Telegram Setup Guide

Follow these steps to configure Telegram notifications:

### Step 1: Create Your Telegram Bot
1. Open Telegram and search for `@BotFather`.
2. Send `/newbot` and follow the prompts to choose a bot name and username (e.g. `MyNFOAlertsBot`).
3. BotFather will provide an **API Token** formatted like:
   `7123456789:AAHfk32jKLDJSA89234jsdf-example`
4. Copy this token.

### Step 2: Get Your Chat ID
1. Search for your newly created bot in Telegram and click **Start** (or send `/start`).
2. Search for `@userinfobot` or `@RawDataBot` on Telegram and send a message.
3. Note your numerical **Chat ID** (e.g. `123456789`).

### Step 3: Configure Credentials (Two Methods)

#### Method A: Via Environment Variables (Recommended)
Add to your `~/.zshrc` or shell session:
```bash
export TELEGRAM_BOT_TOKEN="your_bot_token_here"
export TELEGRAM_CHAT_ID="your_chat_id_here"
```

#### Method B: Via `alert_config.json`
Edit [backtesting/9_26_ema_cross/alert_config.json](file:///Users/mac/Desktop/openalgo/backtesting/9_26_ema_cross/alert_config.json):
```json
{
  "channels": {
    "telegram": {
      "enabled": true,
      "bot_token": "your_bot_token_here",
      "chat_id": "your_chat_id_here",
      "retry_attempts": 3,
      "retry_backoff_seconds": 2.0,
      "timeout_seconds": 10
    },
    "desktop": {
      "enabled": true,
      "sound": "Submarine"
    },
    "console": {
      "enabled": true
    }
  }
}
```

### Step 4: Verify Delivery
Run the test-alert command:
```bash
python3 backtesting/9_26_ema_cross/9_26_ema_cross.py --test-alert
```

---

## 4. Alert Message Format

Every qualifying signal generates a structured notification:

```
🚨 BULLISH SIGNAL — PAPER / INFORMATIONAL ONLY

Strategy: 9/26 EMA CROSS V1.0
Exchange/Instrument: NFO Stock Futures
Symbol: RELIANCE
Signal Timestamp: 2026-09-08 14:15:00 IST
Timeframe: 1-Hour Completed Candle
Signal Price: ₹1,285.50

📊 Technical Indicators:
• EMA 9: ₹1,286.00
• EMA 26: ₹1,280.00 (+0.43%)
• MACD Line: 2.50
• MACD Signal: 1.80
• Prior Candle RVOL: 1.25 (Gate: ≥ 0.80)
• Daily Macro Regime: Daily Close ₹1,290.00 > Daily EMA 50 ₹1,260.00

⚡ Confirmation Details:
• Sequence: SAME_CANDLE (Separation: 0 completed candles)
• EMA 9/26 Cross Time: 2026-09-08 14:15:00
• MACD Cross Time: 2026-09-08 14:15:00

⚠️ Notice: Informational / Paper screening alert only. This does not constitute
financial advice, trade recommendation, or guaranteed execution. Live orders are strictly prohibited.
```

---

## 5. Duplicate Prevention & Deduplication Architecture

The alert system enforces robust multi-tier deduplication:
1. **Unique Signal ID:** Generated as `9_26_EMA_CROSS_V1.0_{SYMBOL}_{CANDLE_TIMESTAMP}`.
2. **Persistent Store:** Logged to [state.json](file:///Users/mac/Desktop/openalgo/backtesting/9_26_ema_cross/state.json) atomically.
3. **Repeated Scan Protection:** Repeated scans of the same completed candle do not generate repeat notifications.
4. **Targeted Telegram Retry:** If Telegram delivery fails due to a network glitch, delivery is retried on subsequent scan cycles without repeating desktop notifications.
5. **Completed Candle Guard:** The engine checks candle timestamps against `get_completed_1h_candles()`. Incomplete forming candles are safely dropped.

---

## 6. Operational Controls & Commands

All operations are managed via the unified CLI entry point:

| Action | Command Line | Description |
| :--- | :--- | :--- |
| **Start Daemon** | `python3 backtesting/9_26_ema_cross/9_26_ema_cross.py --start` | Starts background scanning loop; writes PID to heartbeat. |
| **Stop Daemon** | `python3 backtesting/9_26_ema_cross/9_26_ema_cross.py --stop` | Sends SIGTERM to running PID and marks status as `STOPPED`. |
| **Restart Daemon**| `python3 backtesting/9_26_ema_cross/9_26_ema_cross.py --restart` | Cleanly stops running daemon and spawns fresh instance. |
| **System Status** | `python3 backtesting/9_26_ema_cross/9_26_ema_cross.py --status` | Checks PID vitality, uptime, last scan time, and channel readiness. |
| **Test Alert** | `python3 backtesting/9_26_ema_cross/9_26_ema_cross.py --test-alert` | Dispatches mock test notification across all enabled channels. |
| **Single Scan** | `python3 backtesting/9_26_ema_cross/9_26_ema_cross.py --run-once` | Runs a single scan pass across all 31 instruments and prints table. |
| **Run Test Suite**| `python3 backtesting/9_26_ema_cross/9_26_ema_cross.py --test` | Executes all 30 automated verification test cases. |

---

## 7. Verification & Reliability Test Summary

The test suite validates both strategy logic (18 cases) and alert infrastructure (12 cases):

```bash
python3 backtesting/9_26_ema_cross/9_26_ema_cross.py --test
```

### Strategy Logic Verification (18 Cases)
- `test_01_ema_bullish_crossover`: Fresh crossover recognition, ignores already bullish alignment. [PASS]
- `test_02_macd_bullish_crossover`: Fresh crossover recognition, ignores already bullish alignment. [PASS]
- `test_03_both_crossovers_same_candle`: Same-candle confirmation ($N=0$). [PASS]
- `test_04_ema_first_macd_second`: Sequence EMA first -> MACD second ($N=1$). [PASS]
- `test_05_macd_first_ema_second`: Sequence MACD first -> EMA second ($N=1$). [PASS]
- `test_06_exact_two_candle_boundary`: Boundary test at exact 2-candle separation ($N=2$). [PASS]
- `test_07_three_candle_rejection`: Rejection of 3-candle separation ($N > 2$). [PASS]
- `test_08_rvol_below_threshold`: Rejection when prior completed candle $\text{RVOL} < 0.80$. [PASS]
- `test_09_daily_close_below_ema50`: Rejection when daily close $\le \text{Daily EMA 50}$. [PASS]
- `test_10_incomplete_candle_rejection`: Forming candles dropped before bar completion. [PASS]
- `test_11_duplicate_alert_prevention`: Alert deduplication across repeat scans. [PASS]
- `test_12_restart_and_state_recovery`: Persistent state preservation across restarts. [PASS]
- `test_13_multiple_instruments`: Independent multi-instrument scanning and state isolation. [PASS]
- `test_14_missing_candle_handling`: Index-based separation unaffected by time/weekend gaps. [PASS]
- `test_15_api_disconnection_and_recovery`: Graceful handling of network / provider timeouts. [PASS]
- `test_16_invalid_or_insufficient_historical_data`: Safe handling of empty or short series. [PASS]
- `test_17_paper_only_safety_enforcement`: Prohibits live order execution (`RuntimeError`). [PASS]
- `test_18_no_modification_of_original_emacross_files`: Verifies EMACROSS V5.0 files remain 100% clean. [PASS]

### Alert Infrastructure Verification (12 Cases)
- `test_01_alert_formatting`: Validates structured HTML formatting and mandatory disclaimer. [PASS]
- `test_02_telegram_delivery_success`: Mock HTTP 200 delivery verification. [PASS]
- `test_03_telegram_delivery_not_configured`: Safe execution when credentials are not set. [PASS]
- `test_04_desktop_notification_delivery`: Native macOS notification trigger via osascript. [PASS]
- `test_05_duplicate_prevention`: Re-scans on same signal ID do not duplicate alerts. [PASS]
- `test_06_restart_and_state_recovery`: Preserves sent alerts across process restarts. [PASS]
- `test_07_failed_delivery_retry`: Retries failed Telegram alerts without repeating desktop alerts. [PASS]
- `test_08_incomplete_candle_rejection`: Drop active forming candle at session boundaries. [PASS]
- `test_09_missing_data_handling`: Safe return of `INSUFFICIENT_DATA`. [PASS]
- `test_10_network_failure_recovery`: Handles connection timeout without crashing. [PASS]
- `test_11_configuration_validation`: Interpolation of environment variables and defaults. [PASS]
- `test_12_safety_lock`: Hard lock prevents order placement or trading mode. [PASS]

**Overall Result: 30 / 30 Tests PASSED (100%).**
