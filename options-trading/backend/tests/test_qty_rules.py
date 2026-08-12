"""Lot alignment + freeze slicing for NSE/BSE FO orders."""

from app.market.instruments import UNDERLYINGS
from app.market.qty_rules import (
    align_qty,
    freeze_chunk,
    infer_underlying,
    resolve_lot_and_freeze,
    slice_quantity,
)


def test_align_qty_floor_nearest_ceil():
    assert align_qty(2800, 120) == 2760
    assert align_qty(119, 120) == 0
    assert align_qty(121, 120, round_mode="ceil") == 240
    assert align_qty(130, 120, round_mode="nearest") == 120
    assert align_qty(0, 75) == 0


def test_freeze_chunk_is_lot_multiple():
    assert freeze_chunk(2800, 120) == 2760
    assert freeze_chunk(2501, 500) == 2500
    assert freeze_chunk(2700, 550) == 2200
    assert freeze_chunk(700, 150) == 600
    assert freeze_chunk(1800, 75) == 1800


def test_slice_quantity_above_freeze():
    # MIDCPNIFTY: 30 lots = 3600, freeze chunk 2760
    slices = slice_quantity(3600, 120, 2800)
    assert slices
    assert all(s % 120 == 0 for s in slices)
    assert all(s <= 2760 for s in slices)
    assert sum(slices) == 3600

    # RELIANCE above freeze
    slices = slice_quantity(5000, 500, 2501)
    assert slices == [2500, 2500]
    assert all(s % 500 == 0 for s in slices)


def test_slice_rejects_non_lot_remainder():
    assert slice_quantity(100, 75, 1800) == [75]  # floors to 1 lot
    assert slice_quantity(40, 75, 1800) == []


def test_lots_per_order_cap():
    slices = slice_quantity(750, 75, 1800, lots_per_order=2)
    assert slices == [150, 150, 150, 150, 150]


def test_static_freeze_values_are_lot_multiples():
    for sym, meta in UNDERLYINGS.items():
        lot = int(meta["lot_size"])
        freeze = int(meta["freeze_qty"])
        assert freeze % lot == 0, f"{sym}: freeze {freeze} not multiple of lot {lot}"


def test_resolve_known_underlyings():
    lot, freeze = resolve_lot_and_freeze("NIFTY")
    assert lot == 75
    assert freeze >= lot
    assert freeze_chunk(freeze, lot) == (freeze // lot) * lot

    lot, freeze = resolve_lot_and_freeze("MIDCPNIFTY")
    assert lot == 120
    assert freeze_chunk(freeze, lot) % lot == 0


def test_infer_underlying():
    assert infer_underlying("NIFTY25JAN2424500CE") == "NIFTY"
    assert infer_underlying("NIFTY 25JAN2024 CE 24500") == "NIFTY"
    assert infer_underlying("BANKNIFTY25JAN2452000PE") == "BANKNIFTY"
    assert infer_underlying("MIDCPNIFTY25JAN2413000CE") == "MIDCPNIFTY"
