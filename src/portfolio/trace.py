"""Readable execution output for committed simulation events."""
from .domain import ASSETS, LOT


def money(paise):
    rupees, cents = divmod(abs(paise), 100)
    return f"{'-' if paise < 0 else ''}INR {rupees:,}.{cents:02d}"


def trade_line(outcome, before, after):
    order = outcome["order"]
    asset = order["asset"]
    name = ASSETS[asset]
    side = "BUY" if order["lots"] > 0 else "SELL"
    if not outcome["lots"]:
        if outcome["reason"] == "MANDATE_CHANGED":
            detail = (f"order mandate v{order['version']}, current mandate v{outcome['policy']}; "
                      "the order is no longer authorized")
        elif outcome["reason"] == "NO_LIQUIDITY":
            detail = "no units were available at the simulated open"
        else:
            detail = outcome["reason"].lower().replace("_", " ")
        return (f"CANCELED {side} {abs(order['lots']) * LOT[asset]} {name} units; "
                f"{detail}. Cash {money(after[0])}, holdings {after[1][asset] * LOT[asset]} units.")

    filled = abs(outcome["lots"]) * LOT[asset]
    requested = abs(order["lots"]) * LOT[asset]
    status = f"FILLED {side} {filled} {name} units"
    if filled < requested:
        status += f" ({requested} requested; remainder canceled)"
    return (
        f"{status} at {money(outcome['price'])}/unit; "
        f"trade value {money(filled * outcome['price'])}; fee {money(outcome['fee'])}. "
        f"Cash {money(before[0])} -> {money(after[0])}; "
        f"{name} holdings {before[1][asset] * LOT[asset]} -> {after[1][asset] * LOT[asset]} units."
    )
