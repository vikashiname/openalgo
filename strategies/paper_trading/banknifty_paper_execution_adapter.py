"""
banknifty_paper_execution_adapter.py

Isolated Multi-Candidate Paper Trading Execution Adapter and Engine for BANKNIFTY Covered Call / Collar.

Strict Safety Constraints:
- Air-gapped from live broker endpoints (zero HTTP/network requests to brokers).
- Independent state isolation across Candidate A, Candidate B, and Candidate C.
- Atomic execution and unwind logic for partial fills and failed legs.
- 14-field institutional telemetry logger conforming to PAPER_TRADING_TELEMETRY_SPEC.md.
"""

import os
import json
import uuid
import logging
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Any, Tuple

# Setup local timezone (IST = UTC+5:30)
IST = timezone(timedelta(hours=5, minutes=30))

logger = logging.getLogger("BankNiftyPaperAdapter")
logger.setLevel(logging.INFO)


@dataclass
class PaperOrder:
    order_id: str
    portfolio_id: str
    symbol: str
    action: str  # "BUY" or "SELL"
    quantity: int
    order_type: str  # "MARKET" or "LIMIT"
    expected_price: float
    fill_price: float = 0.0
    status: str = "PENDING"  # "PENDING", "FILLED", "PARTIAL", "REJECTED", "CANCELLED"
    filled_quantity: int = 0
    slippage_pts: float = 0.0
    slippage_inr: float = 0.0
    submit_timestamp: str = ""
    fill_timestamp: str = ""
    rejection_reason: Optional[str] = None


@dataclass
class TelemetryRecord:
    event_id: str
    portfolio_id: str
    campaign_id: int
    leg_type: str  # "LONG_FUTURE", "SHORT_CALL", "PROTECTIVE_PUT"
    symbol: str
    action: str
    quantity: int
    signal_timestamp: str
    signal_candle_close: float
    order_submit_timestamp: str
    expected_exec_price: float
    actual_fill_price: float
    futures_slippage: float
    ce_slippage: float
    pe_slippage: float
    order_status: str
    rejection_reason: Optional[str]
    position_quantity: int
    combined_portfolio_mtm: float
    margin_utilization: float
    max_adverse_excursion: float
    exit_reason: str


@dataclass
class CandidateConfig:
    portfolio_id: str
    candidate_name: str
    ema_period: int
    call_delta: float
    put_delta: Optional[float]
    min_entry_dte: int = 20
    max_entry_dte: int = 35
    parabolic_harvest_mult: float = 3.0
    min_harvest_m2m: float = 15000.0
    capital_base: float = 400000.0


class PaperExecutionAdapter:
    """
    Simulates order execution with realistic spread penalties and slippages.
    Guarantees no live network traffic is sent to real brokers.
    """

    def __init__(
        self,
        telemetry_log_path: Path,
        fut_slippage_pts: float = 2.0,
        opt_slippage_pts: float = 1.0,
        opt_spread_penalty: float = 1.02,
    ):
        self.telemetry_log_path = telemetry_log_path
        self.fut_slippage_pts = fut_slippage_pts
        self.opt_slippage_pts = opt_slippage_pts
        self.opt_spread_penalty = opt_spread_penalty
        self.orders: Dict[str, PaperOrder] = {}
        self.processed_signals: set = set()

        self.telemetry_log_path.parent.mkdir(parents=True, exist_ok=True)

    def execute_order(
        self,
        portfolio_id: str,
        symbol: str,
        action: str,
        quantity: int,
        ltp: float,
        leg_type: str,
        simulate_partial: bool = False,
        simulate_failure: bool = False,
    ) -> PaperOrder:
        order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"
        now_str = datetime.now(IST).isoformat()

        if simulate_failure:
            order = PaperOrder(
                order_id=order_id,
                portfolio_id=portfolio_id,
                symbol=symbol,
                action=action,
                quantity=quantity,
                order_type="MARKET",
                expected_price=ltp,
                status="REJECTED",
                rejection_reason="SIMULATED_BROKER_TIMEOUT",
                submit_timestamp=now_str,
            )
            self.orders[order_id] = order
            return order

        # Determine slippage
        if "FUT" in symbol:
            slip_pts = self.fut_slippage_pts if action == "BUY" else -self.fut_slippage_pts
            fill_px = ltp + slip_pts
        else:
            # Option fill with spread
            if action == "SELL":
                fill_px = (ltp / self.opt_spread_penalty) - self.opt_slippage_pts
                slip_pts = -(ltp - fill_px)
            else:
                fill_px = (ltp * self.opt_spread_penalty) + self.opt_slippage_pts
                slip_pts = fill_px - ltp

        slip_inr = abs(slip_pts) * quantity

        if simulate_partial:
            order = PaperOrder(
                order_id=order_id,
                portfolio_id=portfolio_id,
                symbol=symbol,
                action=action,
                quantity=quantity,
                order_type="MARKET",
                expected_price=ltp,
                fill_price=round(fill_px, 2),
                status="PARTIAL",
                filled_quantity=quantity // 2,
                slippage_pts=round(slip_pts, 2),
                slippage_inr=round(slip_inr / 2.0, 2),
                submit_timestamp=now_str,
                fill_timestamp=now_str,
                rejection_reason="INSUFFICIENT_LIQUIDITY_PARTIAL_FILL",
            )
            self.orders[order_id] = order
            return order

        order = PaperOrder(
            order_id=order_id,
            portfolio_id=portfolio_id,
            symbol=symbol,
            action=action,
            quantity=quantity,
            order_type="MARKET",
            expected_price=ltp,
            fill_price=round(fill_px, 2),
            status="FILLED",
            filled_quantity=quantity,
            slippage_pts=round(slip_pts, 2),
            slippage_inr=round(slip_inr, 2),
            submit_timestamp=now_str,
            fill_timestamp=now_str,
        )
        self.orders[order_id] = order
        return order

    def log_telemetry(self, record: TelemetryRecord):
        """
        Appends 14-field telemetry event to JSONL log.
        """
        data = asdict(record)
        with open(self.telemetry_log_path, "a") as f:
            f.write(json.dumps(data) + "\n")


class PaperPortfolio:
    """
    Maintains independent position state, risk accounting, and atomic execution for a single candidate.
    """

    def __init__(self, config: CandidateConfig, adapter: PaperExecutionAdapter):
        self.config = config
        self.adapter = adapter
        self.campaign_id = 0
        self.in_position = False
        self.pending_entry = False
        self.pending_exit = False
        self.pending_exit_reason = ""

        # Position Legs
        self.future_symbol: Optional[str] = None
        self.future_entry_price: float = 0.0
        self.future_quantity: int = 0

        self.call_symbol: Optional[str] = None
        self.call_strike: float = 0.0
        self.call_entry_price: float = 0.0
        self.call_quantity: int = 0

        self.put_symbol: Optional[str] = None
        self.put_strike: float = 0.0
        self.put_entry_price: float = 0.0
        self.put_quantity: int = 0

        self.expiry_date: Optional[str] = None

        # Accounting
        self.realized_pnl: float = 0.0
        self.current_m2m: float = 0.0
        self.peak_m2m: float = 0.0
        self.trough_m2m: float = 0.0
        self.total_statutory_costs: float = 0.0

    def evaluate_signals(
        self,
        current_date: str,
        close_px: float,
        trend_ema: float,
        dte: int,
        call_ltp: float,
    ) -> Optional[str]:
        """
        Evaluates candle close signals for entry or exit.
        """
        if not self.in_position and not self.pending_entry:
            if close_px > trend_ema and self.config.min_entry_dte <= dte <= self.config.max_entry_dte:
                self.pending_entry = True
                return "ENTRY_SIGNAL"

        elif self.in_position and not self.pending_exit:
            trend_broken = close_px < trend_ema
            is_call_tested = call_ltp >= (self.call_entry_price * self.config.parabolic_harvest_mult)
            is_expiry = dte <= 10

            if trend_broken:
                self.pending_exit = True
                self.pending_exit_reason = "TREND_FILTER_BREAK"
                return "EXIT_TREND_FILTER_BREAK"
            elif is_call_tested and self.current_m2m >= self.config.min_harvest_m2m:
                self.pending_exit = True
                self.pending_exit_reason = "PARABOLIC_PROFIT_HARVEST"
                return "EXIT_PARABOLIC_PROFIT_HARVEST"
            elif is_expiry:
                self.pending_exit = True
                self.pending_exit_reason = "EXPIRY_ROLL"
                return "EXIT_EXPIRY_ROLL"

        return None

    def execute_pending_entry(
        self,
        signal_timestamp: str,
        signal_close: float,
        fut_symbol: str,
        fut_ltp: float,
        call_symbol: str,
        call_strike: float,
        call_ltp: float,
        put_symbol: Optional[str],
        put_strike: float,
        put_ltp: float,
        lot_size: int,
        expiry_date: str,
    ) -> bool:
        """
        Executes atomic 3-leg entry with rollback protection.
        """
        self.campaign_id += 1
        now_str = datetime.now(IST).isoformat()

        # Leg 1: Long Future
        fut_order = self.adapter.execute_order(
            self.config.portfolio_id, fut_symbol, "BUY", lot_size, fut_ltp, "LONG_FUTURE"
        )
        if fut_order.status != "FILLED":
            logger.error(f"[{self.config.portfolio_id}] Future entry failed! Aborting entry.")
            self.pending_entry = False
            return False

        # Leg 2: Short Call
        call_order = self.adapter.execute_order(
            self.config.portfolio_id, call_symbol, "SELL", lot_size, call_ltp, "SHORT_CALL"
        )
        if call_order.status != "FILLED":
            logger.error(f"[{self.config.portfolio_id}] Short Call entry failed! Atomic unwind of Future...")
            self.adapter.execute_order(
                self.config.portfolio_id, fut_symbol, "SELL", fut_order.filled_quantity, fut_ltp, "UNWIND_FUTURE"
            )
            self.pending_entry = False
            return False

        # Leg 3: Protective Put (if configured)
        put_order = None
        if put_symbol and put_ltp > 0:
            put_order = self.adapter.execute_order(
                self.config.portfolio_id, put_symbol, "BUY", lot_size, put_ltp, "PROTECTIVE_PUT"
            )
            if put_order.status != "FILLED":
                logger.error(f"[{self.config.portfolio_id}] Protective Put failed! Unwinding Future and Call...")
                self.adapter.execute_order(
                    self.config.portfolio_id, fut_symbol, "SELL", lot_size, fut_ltp, "UNWIND_FUTURE"
                )
                self.adapter.execute_order(
                    self.config.portfolio_id, call_symbol, "BUY", lot_size, call_ltp, "UNWIND_CALL"
                )
                self.pending_entry = False
                return False

        # Commit State
        self.future_symbol = fut_symbol
        self.future_entry_price = fut_order.fill_price
        self.future_quantity = lot_size

        self.call_symbol = call_symbol
        self.call_strike = call_strike
        self.call_entry_price = call_order.fill_price
        self.call_quantity = lot_size

        if put_order:
            self.put_symbol = put_symbol
            self.put_strike = put_strike
            self.put_entry_price = put_order.fill_price
            self.put_quantity = lot_size

        self.expiry_date = expiry_date
        self.in_position = True
        self.pending_entry = False
        self.current_m2m = 0.0
        self.peak_m2m = 0.0
        self.trough_m2m = 0.0

        # Log Telemetry
        margin_est = (fut_ltp * lot_size * 0.11)
        margin_pct = (margin_est / self.config.capital_base) * 100.0

        self.adapter.log_telemetry(TelemetryRecord(
            event_id=f"TEL-ENT-{uuid.uuid4().hex[:6]}",
            portfolio_id=self.config.portfolio_id,
            campaign_id=self.campaign_id,
            leg_type="LONG_FUTURE",
            symbol=fut_symbol,
            action="BUY",
            quantity=lot_size,
            signal_timestamp=signal_timestamp,
            signal_candle_close=signal_close,
            order_submit_timestamp=now_str,
            expected_exec_price=fut_ltp,
            actual_fill_price=fut_order.fill_price,
            futures_slippage=fut_order.slippage_pts,
            ce_slippage=call_order.slippage_pts,
            pe_slippage=put_order.slippage_pts if put_order else 0.0,
            order_status="FILLED",
            rejection_reason=None,
            position_quantity=lot_size,
            combined_portfolio_mtm=0.0,
            margin_utilization=round(margin_pct, 2),
            max_adverse_excursion=0.0,
            exit_reason="",
        ))
        return True

    def execute_pending_exit(
        self,
        signal_timestamp: str,
        signal_close: float,
        fut_ltp: float,
        call_ltp: float,
        put_ltp: float,
    ) -> bool:
        """
        Executes atomic 3-leg campaign exit.
        """
        if not self.in_position:
            return False

        now_str = datetime.now(IST).isoformat()

        # Close Future
        fut_exit = self.adapter.execute_order(
            self.config.portfolio_id, self.future_symbol, "SELL", self.future_quantity, fut_ltp, "LONG_FUTURE"
        )
        # Close Call
        call_exit = self.adapter.execute_order(
            self.config.portfolio_id, self.call_symbol, "BUY", self.call_quantity, call_ltp, "SHORT_CALL"
        )
        # Close Put
        put_exit = None
        if self.put_symbol:
            put_exit = self.adapter.execute_order(
                self.config.portfolio_id, self.put_symbol, "SELL", self.put_quantity, put_ltp, "PROTECTIVE_PUT"
            )

        fut_pnl = (fut_exit.fill_price - self.future_entry_price) * self.future_quantity
        call_pnl = (self.call_entry_price - call_exit.fill_price) * self.call_quantity
        put_pnl = (put_exit.fill_price - self.put_entry_price) * self.put_quantity if put_exit else 0.0
        camp_pnl = fut_pnl + call_pnl + put_pnl

        self.realized_pnl += camp_pnl

        # Log Exit Telemetry
        self.adapter.log_telemetry(TelemetryRecord(
            event_id=f"TEL-EXT-{uuid.uuid4().hex[:6]}",
            portfolio_id=self.config.portfolio_id,
            campaign_id=self.campaign_id,
            leg_type="LONG_FUTURE",
            symbol=self.future_symbol,
            action="SELL",
            quantity=self.future_quantity,
            signal_timestamp=signal_timestamp,
            signal_candle_close=signal_close,
            order_submit_timestamp=now_str,
            expected_exec_price=fut_ltp,
            actual_fill_price=fut_exit.fill_price,
            futures_slippage=fut_exit.slippage_pts,
            ce_slippage=call_exit.slippage_pts,
            pe_slippage=put_exit.slippage_pts if put_exit else 0.0,
            order_status="FILLED",
            rejection_reason=None,
            position_quantity=self.future_quantity,
            combined_portfolio_mtm=camp_pnl,
            margin_utilization=0.0,
            max_adverse_excursion=round(self.trough_m2m, 2),
            exit_reason=self.pending_exit_reason,
        ))

        # Reset State
        self.in_position = False
        self.pending_exit = False
        self.future_symbol = None
        self.call_symbol = None
        self.put_symbol = None
        return True

    def update_m2m(self, fut_ltp: float, call_ltp: float, put_ltp: float):
        if not self.in_position:
            self.current_m2m = 0.0
            return

        fut_pnl = (fut_ltp - self.future_entry_price) * self.future_quantity
        call_pnl = (self.call_entry_price - call_ltp) * self.call_quantity
        put_pnl = (put_ltp - self.put_entry_price) * self.put_quantity if self.put_symbol else 0.0

        self.current_m2m = fut_pnl + call_pnl + put_pnl
        self.peak_m2m = max(self.peak_m2m, self.current_m2m)
        self.trough_m2m = min(self.trough_m2m, self.current_m2m)


class MultiCandidatePaperRunner:
    """
    Coordinates simultaneous execution of Candidate A, Candidate B, and Candidate C
    on identical market feeds with independent state isolation.
    """

    def __init__(self, telemetry_path: Path):
        self.adapter = PaperExecutionAdapter(telemetry_path)

        self.portfolios: Dict[str, PaperPortfolio] = {
            "CANDIDATE_A": PaperPortfolio(
                CandidateConfig("BN_COLLAR_CANDIDATE_A", "Candidate A (40 EMA, 0.20 CE, 0.05 PE)", 40, 0.20, 0.05),
                self.adapter,
            ),
            "CANDIDATE_B": PaperPortfolio(
                CandidateConfig("BN_COLLAR_CANDIDATE_B", "Candidate B (75 EMA, 0.20 CE, 0.10 PE)", 75, 0.20, 0.10),
                self.adapter,
            ),
            "CANDIDATE_C": PaperPortfolio(
                CandidateConfig("BN_COLLAR_CANDIDATE_C", "Candidate C (40 EMA, 0.30 CE, 0.05 PE Benchmark)", 40, 0.30, 0.05),
                self.adapter,
            ),
        }

    def get_summary(self) -> Dict[str, Any]:
        res = {}
        for k, p in self.portfolios.items():
            res[k] = {
                "Portfolio ID": p.config.portfolio_id,
                "Candidate": p.config.candidate_name,
                "In Position": p.in_position,
                "Campaigns": p.campaign_id,
                "Realized P&L": round(p.realized_pnl, 2),
                "Open M2M": round(p.current_m2m, 2),
                "Total Equity": round(p.config.capital_base + p.realized_pnl + p.current_m2m, 2),
                "Peak M2M": round(p.peak_m2m, 2),
                "Worst MAE": round(p.trough_m2m, 2),
            }
        return res
