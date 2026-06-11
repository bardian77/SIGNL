"""Position-sizing and trade-gating math for the signl bot.

Pure functions — no I/O, no AI calls. Each function validates its inputs and
returns either a number/boolean or, on error, raises :class:`ValueError`.
"""

from __future__ import annotations


def _check_probability(probability: float) -> float:
    """Coerce ``probability`` to a fraction in [0, 1]; accept 0–100 percent."""
    try:
        p = float(probability)
    except (TypeError, ValueError) as exc:
        raise ValueError("probability must be numeric") from exc
    if p > 1.0:
        p = p / 100.0
    if not 0.0 <= p <= 1.0:
        raise ValueError("probability must be in [0, 1] or [0, 100]")
    return p


def _check_price_cents(yes_price_cents: int) -> float:
    """Validate ``yes_price_cents`` and return the decimal price (0.01–0.99)."""
    try:
        cents = int(yes_price_cents)
    except (TypeError, ValueError) as exc:
        raise ValueError("yes_price_cents must be an integer") from exc
    if not 1 <= cents <= 99:
        raise ValueError("yes_price_cents must be between 1 and 99 (inclusive)")
    return cents / 100.0


def kelly_criterion(probability: float, yes_price_cents: int) -> float:
    """Return the full-Kelly fraction of bankroll to wager on YES.

    For a binary Kalshi YES contract bought at decimal price ``q``, a $1 stake
    pays out $1/q on a YES resolution and $0 otherwise. The classic Kelly
    formula with net odds ``b = 1/q - 1`` is::

        f* = (p * b - (1 - p)) / b

    Returns 0.0 when the bet has zero or negative edge.
    """
    p = _check_probability(probability)
    q = _check_price_cents(yes_price_cents)
    b = (1.0 / q) - 1.0
    if b <= 0:
        return 0.0
    f = (p * b - (1.0 - p)) / b
    return max(0.0, f)


def fractional_kelly(
    probability: float, yes_price_cents: int, fraction: float = 0.25
) -> float:
    """Return ``fraction`` of the full-Kelly stake (default 25% Kelly)."""
    try:
        fraction = float(fraction)
    except (TypeError, ValueError) as exc:
        raise ValueError("fraction must be numeric") from exc
    if not 0.0 < fraction <= 1.0:
        raise ValueError("fraction must be in (0, 1]")
    return fraction * kelly_criterion(probability, yes_price_cents)


def market_implied_probability(yes_price_cents: int) -> float:
    """Convert a YES price in cents to an implied probability (0.0–1.0)."""
    return _check_price_cents(yes_price_cents)


def edge(probability: float, yes_price_cents: int) -> float:
    """Return ``estimated_probability - implied_probability`` as a fraction."""
    p = _check_probability(probability)
    q = _check_price_cents(yes_price_cents)
    return p - q


def should_trade(
    probability: float, yes_price_cents: int, min_edge: float = 0.05
) -> bool:
    """Return ``True`` when the YES edge exceeds ``min_edge`` (fractional)."""
    try:
        threshold = float(min_edge)
    except (TypeError, ValueError) as exc:
        raise ValueError("min_edge must be numeric") from exc
    return edge(probability, yes_price_cents) > threshold


def calculate_position_size(
    probability: float,
    yes_price_cents: int,
    balance_cents: int,
    max_position_pct: float = 0.05,
    kelly_fraction: float = 0.25,
    min_contracts: int = 1,
    max_contracts: int = 100,
) -> int:
    """Compute the number of YES contracts to buy.

    The stake is the smaller of (fractional-Kelly stake, ``max_position_pct``
    of balance). The result is clipped to ``[min_contracts, max_contracts]``
    and rounded down to an integer. Returns 0 when there is no edge or when
    the balance is too small to afford even one contract at the limit price.
    """
    p = _check_probability(probability)
    price_decimal = _check_price_cents(yes_price_cents)
    try:
        balance = int(balance_cents)
    except (TypeError, ValueError) as exc:
        raise ValueError("balance_cents must be an integer") from exc
    if balance <= 0:
        return 0
    try:
        cap_pct = float(max_position_pct)
    except (TypeError, ValueError) as exc:
        raise ValueError("max_position_pct must be numeric") from exc
    if not 0.0 < cap_pct <= 1.0:
        raise ValueError("max_position_pct must be in (0, 1]")
    try:
        min_contracts = int(min_contracts)
        max_contracts = int(max_contracts)
    except (TypeError, ValueError) as exc:
        raise ValueError("min/max_contracts must be integers") from exc
    if min_contracts < 1 or max_contracts < min_contracts:
        raise ValueError("min_contracts must be >= 1 and <= max_contracts")

    kelly_frac = fractional_kelly(p, yes_price_cents, fraction=kelly_fraction)
    if kelly_frac <= 0:
        return 0

    stake_cents_kelly = kelly_frac * balance
    stake_cents_cap = cap_pct * balance
    stake_cents = min(stake_cents_kelly, stake_cents_cap)
    contracts = int(stake_cents // (price_decimal * 100.0))
    if contracts < min_contracts:
        if stake_cents_cap >= price_decimal * 100.0:
            return 0
        return 0
    return max(min_contracts, min(contracts, max_contracts))


def expected_value_per_contract(
    probability: float, yes_price_cents: int
) -> float:
    """Return the expected profit in cents per single YES contract."""
    p = _check_probability(probability)
    cents = _check_price_cents(yes_price_cents) * 100.0
    return p * (100.0 - cents) - (1.0 - p) * cents


if __name__ == "__main__":
    examples = [
        (0.65, 50, 10000),
        (0.40, 50, 10000),
        (0.55, 50, 10000),
        (0.80, 30, 10000),
    ]
    for prob, price, bal in examples:
        f = kelly_criterion(prob, price)
        ff = fractional_kelly(prob, price)
        n = calculate_position_size(prob, price, bal)
        st = should_trade(prob, price)
        ev = expected_value_per_contract(prob, price)
        print(
            f"p={prob:.2f} px={price}¢ bal={bal}¢ -> kelly={f:.3f} "
            f"qKelly={ff:.3f} size={n} should_trade={st} ev={ev:+.2f}¢"
        )
