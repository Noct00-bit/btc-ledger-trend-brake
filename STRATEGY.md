# Strategy: conservative trend-following with a drawdown brake

The bot trades ETH, SOL and RAY against BTC on 15-minute candles. It is
long-only (the market has no short side), so its default state is
holding BTC. It only risks capital when a ratio is in a confirmed
uptrend, and it protects the score's drawdown term — final BTC times
one minus the worst drawdown — by keeping positions few, sized in a
fixed band, and stopped on volatility-scaled distances.

## Indicators (per asset, from closes only)

- EMA(20) and EMA(48) of the BTC-quoted close.
- Momentum z-scores: log return over 24 candles (6h) and 16 candles
  (4h), each divided by realized volatility (standard deviation of
  15-minute log returns over 96 candles) times the square root of the
  lookback. A z of 1.7 means the move is 1.7 standard deviations of
  what that horizon usually delivers.
- Realized volatility over 96 candles, floored at 0.08% per candle.

## Entries

An asset is bought (25% of total holdings) only when all hold:

- at least 40 candles of history and the step is no later than 250 of
  288 (no fresh risk in the last ~9.5 hours);
- EMA(20) above EMA(48);
- 6h momentum z at least 1.7 and 4h momentum z at least 0.4 (the
  trend is strong and still rising, not a stale spike);
- realized volatility at most 1% per candle (no entries into chaos);
- fewer than 3 open positions, total exposure under 95% of equity,
  and enough free BTC for the order (otherwise it sizes down to the
  20% minimum or skips);
- the portfolio is not in a drawdown-brake halt and the asset is not
  in its post-exit cooldown (24 candles).

A profitable position whose 6h z is still at least 1.7 may add one
further 25% buy, at most twice bought per position and only while
total exposure stays under 95%.

## Exits

A position is sold in full (sell 100) when any holds:

- trailing stop: close falls to the highest close since entry minus
  max(2.5%, 14 × realized volatility), capped at 8%;
- hard stop: close falls to the entry fill price minus
  max(1.3%, 9.5 × realized volatility);
- trend exit: after at least 16 candles held, EMA(20) falls below
  EMA(48) while the 4h momentum z is negative — the trend that
  justified the entry is gone, so the capital is recycled instead of
  waiting for a stop;
- the portfolio drawdown brake is active (below).

The bot tracks its own fills exactly (orders fill at the next
candle's open, 0.3% fee, integer pBTC arithmetic mirroring the
replay), so stops are evaluated against the true entry price and
position, not an approximation.

## Portfolio drawdown brake

The bot marks its equity every candle. If equity falls more than
2.0% below its running peak, it sells every position and halts new
entries for 48 candles (12h). Because the score multiplies final BTC
by one minus the worst drawdown, stopping a slide early protects
both factors at once.

## Minimum-trade fallback

An entry with no filled trade ranks below every traded entry. If the
bot has made no trade by step 216, it buys 20% of the lowest-
volatility asset and sells it four candles later, clearing the bar
at a cost of roughly the round-trip fee on a fifth of the book.

## Backtest notes

Parameters were chosen by random search against an exact local
replica of the replay (integer arithmetic, next-open fills, 0.3%
fees), scored on the practice window (2026-12-01 to 2026-12-04) and
on block-bootstrap synthetic windows built from the practice
returns in raw, drift-neutralized and sign-flipped variants, so the
choice had to survive uptrend, flat and downtrend regimes rather
than fit one window. On the practice window the shipped parameters
score 1.0186 BTC (worst drawdown 1.50%, 5 filled trades), against
1.0689 for buy-and-hold ETH, 1.0544 for an equal three-asset
buy-and-hold, and 0.6209 for the kit's candle-momentum baseline.
On 144 synthetic windows from four seeds the median score is
0.984–0.994 per seed, the 20th percentile 0.968–0.982 and the
worst window 0.946–0.957, with a 90th-percentile drawdown of
2.2%. The bot is deterministic: two runs on the same candles give
byte-identical decisions.

Before submission the strategy went through an external challenge
round (two independent AI reviewers: a risk critique and a separate
simulator run over 250 correlated synthetic series in five regimes).
Every proposed change was re-tested on the exact local replica over
the practice window plus 144 synthetic windows from four seeds.
Adopted, because they improved the composite score on three of four
seeds without changing the practice result: warmup shortened from
40 to 32 candles, and the drawdown brake tightened from 3.2% to
2.8% (synthetic 90th-percentile drawdown fell by about 0.3 points
on every seed). Rejected on local evidence: lowering the entry
z-threshold to 0.8–1.0, concentrating into 45% × 2 positions,
loosening the brake to 4.5–5.5%, a tighter trailing stop
(trail_k 10), disabling add-ons, and moving the forced trade
earlier — each worsened the composite, the downtrend median, or
the practice score.

This v2 iteration started from the v1 dev result (rank 1617 of
5648, score 1.0513, only 3 trades against the leader's 50), which
suggested the bot traded too rarely. Loosening the entry was
tested first and rejected on the same 144-window suite: lowering
the z threshold to 0.8–1.2, larger sizing, faster recycling and
shorter EMAs barely raised the trade count (median 4–6) while
worsening the downside, and an aggressive variant that reached
~9–10 median trades dropped the median score to 0.960 — with
0.3% fees and next-open fills, forced frequency is a drag, not
an edge. What did raise frequency without sacrificing the
downside was recycling capital on a trend break: the shipped v2
adds the trend exit, tightens entries (z 1.7 / 0.4), sizes at
25%, and tightens the brake to 2.0%. Against v1 on the same
suite it lifts the 20th percentile from 0.949–0.958 to
0.968–0.982, the worst window from 0.929–0.940 to 0.946–0.957,
the median from 0.981 to 0.992, and the median trade count from
3–4.5 to 5–6, while cutting the 90th-percentile drawdown from
3.2% to 2.2%. Widening the brake back to 2.5–3.5% (a reviewer's
post-FOMC whipsaw concern) was tested and rejected: it bought
~0.002 of median at the cost of a worse worst window on every
seed. The practice score falls from 1.0513 to 1.0186; that trade
is deliberate, because the final ranking replays a future window
where the downside terms, not this window's fit, decide.
