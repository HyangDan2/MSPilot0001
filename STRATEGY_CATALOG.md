# STRATEGY_CATALOG.md — MSPilot0001 (WO-MSP-0002 Stage 03, B0.3)

Baseline strategies `momentum` and `mean_reversion` (v1.0.0, both
policies) plus the Stage 03 Strategy Library: 12 intraday + 12 swing
independent modules (`backend/app/engines/strategy_library/`). Every
strategy declares required features, required provider capabilities,
parameters, signal contract, entry/exit rules, risk conditions, and
withheld conditions. A strategy whose capability or auxiliary data is
unavailable returns WITHHELD with a named reason — never force-activated
on substitute data. Scores are ranking signals in [-100, 100], never
profit probabilities. Implementation-complete ≠ profitability-verified:
profitability is UNVERIFIED on Mock data for every strategy below.

Capability gating in production wiring: capabilities come from the
provider contract matrix; benchmark index bars, investor flow,
disclosures, and financials are read point-in-time from the store.
`sector_bars` and `order_book` are data needs no provider declares yet,
so sector strategies and order-flow imbalance withhold in production
until such data exists (their logic is implemented and unit-tested with
supplied auxiliary data).

## Indicator definitions (Feature Engine)

| Indicator | Warm-up (bars) | Definition |
|---|---|---|
| sma | 19 | SMA(period)[t] = mean(close[t-period+1..t]). Warmup = period-1 (19 at reference period=20). |
| ema | 11 | EMA(period): k=2/(period+1); seeded at t=period-1 with SMA of close[0..period-1]; then EMA[t]=k*close[t]+(1-k)*EMA[t-1]. Warmup = period-1 (11 at reference period=12). |
| rsi | 14 | RSI(period=14), Wilder: avg_gain/avg_loss seeded at t=period as the mean gain/loss of the first `period` close changes, then avg=(avg*(period-1)+current)/period. RSI=100-100/(1+avg_gain/avg_loss); flat (both averages 0) -> 50.0, avg_loss=0<avg_gain -> 100, avg_gain=0<avg_loss -> 0. Warmup = period. |
| macd | 25 | MACD(fast=12, slow=26, signal=9): macd=EMA(fast)-EMA(slow) (EMA seeded as above), valid from t=slow-1; signal=EMA(signal) of the macd line seeded with the SMA of its first `signal` values, valid from t=slow+signal-2 (33 by default); hist=macd-signal. Warmup (macd line) = slow-1 = 25. |
| bollinger | 19 | Bollinger(period=20, k=2): mid=SMA(period); sd=sample stdev of close over period (ddof=1); upper=mid+k*sd; lower=mid-k*sd; width=(upper-lower)/mid (NaN if mid=0); percent_b=(close-lower)/(upper-lower) (NaN if upper=lower). Warmup = period-1. |
| atr | 14 | ATR(period=14), Wilder: TR[t]=max(high-low, |high-close[t-1]|, |low-close[t-1]|) for t>=1; seeded at t=period as mean(TR[1..period]); then ATR=(ATR*(period-1)+TR)/period. Warmup = period. |
| adx | 27 | ADX(period=14), Wilder: +DM/-DM from high/low moves, TR as in ATR; Wilder-smoothed sums seeded at t=period as sum over t=1..period, then S=S-S/period+current. plus_di=100*smoothed(+DM)/smoothed(TR), minus_di likewise (NaN if smoothed TR=0), valid from t=period. DX=100*|plus_di-minus_di|/(plus_di+minus_di) (NaN if denominator 0, e.g. flat series). ADX seeded at t=2*period-1 as mean of the first `period` DX values, then ADX=(ADX*(period-1)+DX)/period. Warmup (adx) = 2*period-1 = 27. |
| vwap_session | 0 | Session VWAP: typical price=(high+low+close)/3; within each KST calendar date of bar_start, VWAP=sum(typical*volume)/sum(volume) cumulatively from the session start; resets each session; NaN while cumulative session volume is 0. Warmup = 0. |
| obv | 0 | OBV: obv[0]=0; for t>=1 obv[t]=obv[t-1]+volume[t] if close rises, -volume[t] if close falls, unchanged if close is flat. Warmup = 0. |
| roc | 10 | ROC(period=10) in percent: 100*(close[t]/close[t-period]-1); NaN if close[t-period]=0. Warmup = period. |
| zscore | 19 | Z-Score(period=20): (close[t]-SMA(period)[t]) / sample stdev of close over period (ddof=1); NaN if stdev=0. Warmup = period-1. |
| relative_strength | 20 | Relative Strength(period=20): relative return vs benchmark, (close[t]/close[t-period]) / (bench[t]/bench[t-period]) - 1, where bench is the benchmark close aligned on bar_start; 0 means the instrument matched the benchmark over the period. NaN if the benchmark is missing at either endpoint. Warmup = period. |
| relative_volume | 20 | Relative Volume(period=20): volume[t] / mean(volume[t-period..t-1]) — trailing mean of the prior `period` bars, excluding the current bar; NaN if that mean is 0. Warmup = period. |
| volatility | 20 | Volatility(period=20, periods_per_year=252): sample stdev (ddof=1) of the last `period` log returns ln(close[t]/close[t-1]), annualised by sqrt(periods_per_year). Warmup = period. |
| rolling_high | 19 | Rolling High(period=20): max(high[t-period+1..t]). Warmup = period-1. |
| rolling_low | 19 | Rolling Low(period=20): min(low[t-period+1..t]). Warmup = period-1. |
| drawdown | 59 | Drawdown(period=60): current=close[t]/max(close[t-period+1..t])-1 (<=0), valid from t=period-1; max=min of `current` over the trailing `period` values of current (most negative, i.e. deepest), valid from t=2*period-2. Warmup (current) = period-1 = 59. |

## Strategy Library (24)

### intraday_opening_range_breakout — Opening Range Breakout (v1.0.0, intraday)
- Required features: open, high, low, close, volume, relative_volume_20
- Required capabilities: intraday_bars
- Parameters: `{'range_bars': 6, 'volume_confirm_multiple': 1.2}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when the latest close breaks above the high of the first range_bars bars of the current session with relative volume at or above volume_confirm_multiple.
- Exit: SELL when the latest close breaks below the opening-range low (exit / short-avoidance); HOLD while price stays inside the range or a breakout lacks volume confirmation.
- Risk: False breakouts in the first session hour; wide opening ranges imply a distant invalidation level at the range low.
- Withheld: WITHHELD without the intraday_bars capability, when the current session has no bar after the opening range, or when relative volume cannot be determined.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### intraday_relative_volume_surge — Relative Volume Surge (v1.0.0, intraday)
- Required features: open, close, relative_volume_20
- Required capabilities: intraday_bars
- Parameters: `{'surge_multiple': 2.0, 'min_move_pct': 0.0}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when relative_volume_20 is at or above surge_multiple and the close is up versus the current session open by more than min_move_pct percent.
- Exit: SELL on the mirror image (volume surge with the close down versus the session open); HOLD when volume is not surging or price is flat.
- Risk: Volume surges also occur at distribution tops and on news spikes that reverse; the session-open reference ignores intraday path.
- Withheld: WITHHELD without intraday_bars, without current-session bars, or when relative_volume_20 is unavailable.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### intraday_vwap_pullback — VWAP Pullback (v1.0.0, intraday)
- Required features: close, vwap_session
- Required capabilities: intraday_bars
- Parameters: `{'pullback_band_pct': 0.3, 'lookback_bars': 8}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when price was extended above session VWAP, pulled back to within pullback_band_pct percent of VWAP within the last lookback_bars bars, and the latest close reclaims above VWAP and above the pullback close.
- Exit: SELL on the mirror image below VWAP; HOLD when no pullback/reclaim sequence is present in the lookback window.
- Risk: VWAP is a session average, not support; pullbacks in a reversing trend keep falling through it.
- Withheld: WITHHELD without intraday_bars, when vwap_session is unavailable, or when the current session has too few bars for the sequence.
- Limitations: Only the latest session VWAP is available, so recent closes are compared against the latest VWAP rather than the VWAP printed at each historical bar; this approximation is documented, not hidden.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### intraday_sector_leadership — Sector Leadership (v1.0.0, intraday)
- Required features: open, close, sector_session_return
- Required capabilities: intraday_bars, sector_bars
- Parameters: `{'excess_threshold_pct': 0.5}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when the instrument session return and the sector session return are both positive and the instrument leads the sector by at least excess_threshold_pct percentage points.
- Exit: SELL on the mirror image (both negative, instrument lagging by the threshold); HOLD otherwise.
- Risk: Sector membership/composition is supplied by the caller; a stale or mismatched sector series invalidates the comparison.
- Withheld: WITHHELD without intraday_bars or sector_bars capability/data, or when either session return cannot be computed.
- Limitations: sector_bars is a data need, not a provider capability: no provider in the current contract serves sector bars, so this strategy is WITHHELD until sector bars are supplied as auxiliary data.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### intraday_previous_high_breakout — Previous Session High Breakout (v1.0.0, intraday)
- Required features: high, low, close, relative_volume_20
- Required capabilities: intraday_bars
- Parameters: `{'volume_boost_multiple': 1.2}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when the latest close breaks above the previous session high.
- Exit: SELL when the latest close breaks below the previous session low; HOLD while price remains inside the previous session range.
- Risk: Previous-session levels are widely watched and prone to stop-run false breaks; relative volume only boosts the score here.
- Withheld: WITHHELD without intraday_bars or when fewer than two sessions of bars are available.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### intraday_gap_up_continuation — Gap Continuation (v1.0.0, intraday)
- Required features: open, close
- Required capabilities: intraday_bars
- Parameters: `{'gap_threshold_pct': 1.0}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when the session opens at least gap_threshold_pct percent above the previous session close and the latest close holds at or above the session open.
- Exit: SELL on the mirror image (gap down, close at or below the open); HOLD when there is no qualifying gap or the gap is not holding.
- Risk: Gap-and-go entries chase overnight news; a failed hold can reverse toward the previous close quickly.
- Withheld: WITHHELD without intraday_bars or when fewer than two sessions of bars are available.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### intraday_range_breakout — Intraday Range Breakout (v1.0.0, intraday)
- Required features: high, low, close, atr_14
- Required capabilities: intraday_bars
- Parameters: `{'lookback_bars': 20, 'atr_expansion_multiple': 1.0}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when the latest close breaks the high of the prior lookback_bars bars (excluding the current bar) with true-range expansion at or above atr_expansion_multiple times the prior average true range.
- Exit: SELL on the mirror breakdown below the prior lookback low with expansion; HOLD inside the range or on an unexpanded breakout.
- Risk: Range breakouts without volatility expansion frequently revert; expansion after a long quiet range can also mark exhaustion.
- Withheld: WITHHELD without intraday_bars, with fewer than lookback_bars + 1 bars, or when ATR expansion cannot be measured (no atr_14 and too few bars for true ranges).
- Limitations: ATR expansion is measured from bar true ranges (mean of last 5 vs prior 14) when history allows, else the latest bar range versus the atr_14 indicator; the method used is not interchangeable.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### intraday_flow_confirmed_breakout — Flow-Confirmed Breakout (v1.0.0, intraday)
- Required features: high, low, close, investor_flow
- Required capabilities: intraday_bars, investor_flow
- Parameters: `{'lookback_bars': 20, 'flow_days': 3}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when the close breaks the prior lookback_bars high and foreign + institution net buying over the most recent flow_days reported days is positive.
- Exit: SELL when the close breaks the prior lookback low with negative foreign + institution net buying; HOLD on unconfirmed breakouts or inside the range.
- Risk: Investor flow is reported daily, so intraday confirmation lags the breakout and may reflect the previous session's positioning.
- Withheld: WITHHELD without intraday_bars/investor_flow capability, without investor_flow records for foreign/institution classes, or with fewer than lookback_bars + 1 bars.
- Limitations: Daily flow granularity limitation: no intraday investor-flow feed exists in the provider contract, so confirmation uses the most recent reported days, never same-session flow.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### intraday_gap_down_reversal — Gap-Down Reversal (v1.0.0, intraday)
- Required features: open, close, vwap_session
- Required capabilities: intraday_bars
- Parameters: `{'gap_threshold_pct': 1.0, 'failed_reclaim_pct': 0.5}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY (reversal) when the session gaps down at least gap_threshold_pct percent versus the previous close and the latest close reclaims the session open and, when vwap_session is available, VWAP as well.
- Exit: SELL when the gap-down reclaim fails: close below the open by at least failed_reclaim_pct percent at the session's lowest close; HOLD otherwise, including when there is no qualifying gap down.
- Risk: Catching a falling gap risks continuation on genuine bad news; the reclaim requirement is the only confirmation.
- Withheld: WITHHELD without intraday_bars or when fewer than two sessions of bars are available. vwap_session is optional confirmation, so its absence does not withhold.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### intraday_mean_reversion — Intraday Mean Reversion (v1.0.0, intraday)
- Required features: close, zscore_20, vwap_session
- Required capabilities: intraday_bars
- Parameters: `{'entry_zscore': 2.0}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when zscore_20 is at or below -entry_zscore (statistically oversold versus the trailing 20-bar mean).
- Exit: SELL when zscore_20 is at or above +entry_zscore; HOLD between the bands. VWAP deviation, when available, is cited as optional confirmation only.
- Risk: Mean reversion fights trends: a -2 z-score in a genuine repricing can extend to -4 without reverting intraday.
- Withheld: WITHHELD without intraday_bars, without bars, or when zscore_20 is unavailable.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### intraday_disclosure_momentum — Disclosure Momentum (v1.0.0, intraday)
- Required features: open, close, relative_volume_20, disclosures
- Required capabilities: intraday_bars, disclosures
- Parameters: `{'lookback_days': 5, 'volume_confirm_multiple': 1.2, 'reaction_pct': 0.0}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when a disclosure was received within the last lookback_days calendar days (versus the last bar date) and the session reaction is positive: session return above reaction_pct percent with relative volume at or above volume_confirm_multiple.
- Exit: SELL when a recent disclosure meets a negative reaction (session return below -reaction_pct with confirming volume); HOLD when no disclosure is recent or the reaction is unconfirmed.
- Risk: Disclosure content is not parsed: routine filings and material events are treated alike, so reaction confirmation carries the signal and can still be noise.
- Withheld: WITHHELD without intraday_bars/disclosures capability, without disclosure records, or when relative volume cannot be determined.
- Limitations: News data is unavailable in the provider contract; only filed disclosures (receipt_date/report_name) are used, never news or sentiment substitutes.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### intraday_order_flow_imbalance — Order Flow Imbalance (v1.0.0, intraday)
- Required features: bid_volume, ask_volume
- Required capabilities: intraday_bars, order_book
- Parameters: `{'imbalance_threshold': 0.3}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when order_flow_imbalance(bid_volume, ask_volume) is at or above imbalance_threshold; bid/ask volumes are read from params or features if an order-book feed ever supplies them.
- Exit: SELL when imbalance is at or below -imbalance_threshold; HOLD between the thresholds.
- Risk: Displayed book volume can be spoofed or cancelled; a single snapshot imbalance is not executed order flow.
- Withheld: WITHHELD without the order_book capability, or when bid_volume / ask_volume are not supplied even if the capability is claimed.
- Limitations: No provider in the current contract offers order_book data, so this strategy is WITHHELD in practice; only the deterministic imbalance calculation is implemented and unit-tested.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### swing_relative_strength_momentum — Relative Strength Momentum (v1.0.0, swing)
- Required features: close, relative_strength_20, sma_20, sma_60, benchmark_bars
- Required capabilities: historical_bars, index_bars
- Parameters: `{'rs_threshold': 0.0}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when relative_strength_20 versus the benchmark exceeds rs_threshold and the trend is up (sma_20 above sma_60).
- Exit: SELL on the mirror image (relative strength below -rs_threshold with sma_20 below sma_60); HOLD when strength and trend disagree.
- Risk: Relative strength is backward-looking; leadership rotates and a strong 20-day reading can precede mean reversion.
- Withheld: WITHHELD without historical_bars/index_bars capability, without benchmark_bars data, or when relative_strength_20/sma_20/sma_60 is unavailable.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### swing_trend_pullback — Trend Pullback (v1.0.0, swing)
- Required features: close, sma_20, sma_60, rsi_14
- Required capabilities: historical_bars
- Parameters: `{'pullback_band_pct': 2.0, 'rsi_low': 40.0, 'rsi_high': 60.0}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY in an uptrend (sma_20 above sma_60) when the close pulls back to within pullback_band_pct percent of sma_20, rsi_14 is in the [rsi_low, rsi_high] recovery zone, and the latest close bounces above the previous close.
- Exit: SELL on the mirror image in a downtrend (rally to sma_20, RSI in zone, close rolling over); HOLD outside the pullback zone.
- Risk: Pullbacks in a trend that is actually reversing keep falling; the bounce confirmation is a single bar.
- Withheld: WITHHELD without historical_bars, with fewer than 2 bars, or when sma_20/sma_60/rsi_14 is unavailable.
- Limitations: Only the latest RSI is available, so RSI recovery is proxied by RSI in the recovery zone plus a latest-close bounce, not by an RSI series turning up.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### swing_new_high_breakout — New High Breakout (v1.0.0, swing)
- Required features: high, low, close, relative_volume_20
- Required capabilities: historical_bars
- Parameters: `{'lookback_bars': 60, 'volume_confirm_multiple': 1.2}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when the close is at or above the highest high of the prior lookback_bars bars with relative volume at or above volume_confirm_multiple.
- Exit: SELL on the mirror breakdown at or below the prior lookback low with confirming volume; HOLD inside the range or unconfirmed.
- Risk: New highs after extended runs are prone to bull traps; volume confirmation reduces but does not remove that risk.
- Withheld: WITHHELD without historical_bars, with fewer than lookback_bars + 1 bars, or when relative volume cannot be determined.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### swing_volatility_contraction — Volatility Contraction Breakout (v1.0.0, swing)
- Required features: close, bb_upper, bb_lower, bb_width
- Required capabilities: historical_bars
- Parameters: `{'bb_period': 20, 'width_lookback': 60, 'contraction_percentile': 20.0}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when Bollinger width was contracted (pre-breakout width at or below the contraction_percentile of its trailing width_lookback distribution) and the close breaks above bb_upper.
- Exit: SELL on the mirror breakdown below bb_lower after contraction; HOLD when width was not contracted or price stays in the bands.
- Risk: Contraction predicts expansion, not direction; breakouts from tight bases still fail and can reverse through the base.
- Withheld: WITHHELD without historical_bars, with too few bars to build the width distribution, or when bb_upper/bb_lower is unavailable.
- Limitations: Width series is computed from bars as 4 * stdev(close, bb_period) / sma(close, bb_period) (k=2 bands); the pre-breakout bar's width is ranked with a strict-less-than percentile so flat bases rank at the bottom instead of tying upward.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### swing_ma_breakout — Moving Average Breakout (v1.0.0, swing)
- Required features: close, sma_20, sma_60
- Required capabilities: historical_bars
- Parameters: `{'slope_lookback_bars': 5}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when the close crosses above sma_60 (previous close at or below the previous sma_60) while sma_20 is rising versus slope_lookback_bars ago.
- Exit: SELL on the mirror cross below sma_60 with sma_20 falling; HOLD when there is no fresh cross or the slope disagrees.
- Risk: Moving-average crosses whipsaw in sideways markets; the slope filter only partially mitigates that.
- Withheld: WITHHELD without historical_bars, with too few bars for the sma_20 slope, or when sma_20/sma_60 is unavailable.
- Limitations: Previous sma_60 is computed from bars when at least 61 bars are available; with fewer bars the latest sma_60 is used for both sides of the cross, which is an approximation.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### swing_institutional_accumulation — Institutional Accumulation (v1.0.0, swing)
- Required features: close, zscore_20, investor_flow
- Required capabilities: historical_bars, investor_flow
- Parameters: `{'flow_days': 10, 'max_zscore': 2.0}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when cumulative foreign + institution net buying over the most recent flow_days reported days is positive and price is not extended (zscore_20 below max_zscore).
- Exit: SELL on the mirror distribution pattern (negative cumulative net buying, zscore_20 above -max_zscore); HOLD when flow and extension disagree, including buying into an already extended price.
- Risk: Reported flow is daily and can reflect index/hedging trades, not only directional accumulation.
- Withheld: WITHHELD without historical_bars/investor_flow capability, without foreign/institution investor_flow records, or when zscore_20 is unavailable.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### swing_sector_rotation — Sector Rotation (v1.0.0, swing)
- Required features: close, sector_bars, benchmark_bars
- Required capabilities: historical_bars, sector_bars
- Parameters: `{'lookback_bars': 20, 'excess_threshold_pct': 1.0}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when the sector's lookback_bars return beats the benchmark (or the instrument, when no benchmark bars are supplied) by at least excess_threshold_pct percentage points and the instrument's own lookback return is positive (trend alignment).
- Exit: SELL on the mirror image (sector lagging by the threshold with a negative instrument return); HOLD otherwise.
- Risk: Rotation signals lag turning points; sector composition supplied by the caller may not match the instrument's true peer group.
- Withheld: WITHHELD without historical_bars/sector_bars capability/data, or with fewer than lookback_bars + 1 instrument or sector bars.
- Limitations: sector_bars is a data need, not a provider capability: no provider in the current contract serves sector bars, so this strategy is WITHHELD until sector bars are supplied as auxiliary data. A benchmark series shorter than the lookback is ignored and the instrument is used as the comparison leg, as documented.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### swing_range_breakout — Swing Range Breakout (v1.0.0, swing)
- Required features: high, low, close, relative_volume_20
- Required capabilities: historical_bars
- Parameters: `{'lookback_bars': 20, 'volume_confirm_multiple': 1.2}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when the close breaks the high of the prior lookback_bars bars (excluding the current bar) with relative volume at or above volume_confirm_multiple.
- Exit: SELL on the mirror breakdown below the prior lookback low with confirming volume; HOLD inside the range or unconfirmed.
- Risk: Twenty-bar ranges break falsely in choppy markets; volume confirmation is required but not sufficient.
- Withheld: WITHHELD without historical_bars, with fewer than lookback_bars + 1 bars, or when relative volume cannot be determined.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### swing_oversold_reversal — Oversold Reversal (v1.0.0, swing)
- Required features: open, close, rsi_14
- Required capabilities: historical_bars
- Parameters: `{'oversold_rsi': 30.0, 'overbought_rsi': 70.0}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when rsi_14 is at or below oversold_rsi and the latest bar is a bullish reversal bar (close above open and above the previous close).
- Exit: SELL when rsi_14 is at or above overbought_rsi with a bearish reversal bar (close below open and below the previous close); HOLD otherwise, including extremes without a reversal bar.
- Risk: RSI can stay oversold through a downtrend; one reversal bar is weak confirmation and entries can be early.
- Withheld: WITHHELD without historical_bars, with fewer than 2 bars, or when rsi_14 is unavailable.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### swing_earnings_momentum — Earnings Momentum (v1.0.0, swing)
- Required features: close, financials
- Required capabilities: historical_bars, fundamentals
- Parameters: `{'growth_threshold': 0.1}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when latest operating income grows year-over-year (same report_code, prior fiscal year) by more than growth_threshold (fraction, default 10%).
- Exit: SELL when operating income shrinks year-over-year by more than growth_threshold; HOLD for growth inside the threshold band.
- Risk: Operating income can include one-off items and restatements; growth alone says nothing about valuation or guidance.
- Withheld: WITHHELD without historical_bars/fundamentals capability, without financials, or without a latest + prior-year operating income pair (including a zero prior-year amount).
- Limitations: Operating-income matching: account_name containing 'operating income'/'operatingincome' or '영업이익', or account_id containing 'OperatingIncomeLoss'. Records are paired by fiscal_year and report_code so quarters compare with the same quarter a year ago.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### swing_post_earnings_drift — Post-Earnings Drift (v1.0.0, swing)
- Required features: close, financials
- Required capabilities: historical_bars, fundamentals
- Parameters: `{'min_days_since_filing': 1, 'max_days_since_filing': 60, 'growth_threshold': 0.0}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when the latest operating-income filing became available between min_days_since_filing and max_days_since_filing calendar days before the last bar, operating income grew year-over-year by more than growth_threshold, and price has drifted up since the first bar on/after the filing date.
- Exit: SELL on the mirror image (negative growth, negative drift, inside the window); HOLD outside the window or when growth and drift disagree.
- Risk: Drift is measured from daily closes around the filing date, so the initial announcement jump is included in the drift leg.
- Withheld: WITHHELD without historical_bars/fundamentals capability, without financials carrying available_ts, without an operating-income growth pair, or when the filing is after the last bar / no bar exists on or after the filing date.
- Limitations: available_ts is the point-in-time filing availability timestamp; records without it cannot anchor a drift window and are not substituted with period-end dates.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

### swing_quantified_wave — Quantified Wave (Pivot Structure) (v1.0.0, swing)
- Required features: high, low, close
- Required capabilities: historical_bars
- Parameters: `{'pivot_window': 5}`
- Signal contract: BUY = long entry signal; SELL = exit / short-avoidance signal; HOLD = no action on current data; WITHHELD = required capability, auxiliary data, indicator, or bar history unavailable, so no signal is issued. Score in [-100, 100] ranks signal strength from measured quantities (positive leans long, negative leans short/exit); it is not a profit probability.
- Entry: BUY when the deterministic pivot structure is an uptrend (last two pivot highs higher-high, last two pivot lows higher-low) and the close breaks above the last pivot high.
- Exit: SELL when the structure is a downtrend (lower-high + lower-low) and the close breaks below the last pivot low; HOLD when the structure is mixed or the breakout has not occurred.
- Risk: Pivot structure is backward-looking and the last pivot is only confirmed pivot_window bars later, so entries lag the turn.
- Withheld: WITHHELD without historical_bars or when fewer than two pivot highs and two pivot lows can be identified.
- Limitations: Subjective Elliott-wave interpretation is NOT implemented: no wave counts, degrees, or Fibonacci targets. Only the deterministic fractal-pivot sequence (strict extreme versus pivot_window bars on both sides) and its HH/HL versus LH/LL classification are used.
- Profitability: UNVERIFIED (mock data only; Stage 04/05 validation pending)

