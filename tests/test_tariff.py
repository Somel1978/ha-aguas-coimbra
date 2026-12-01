"""Tariff maths, pinned to a real invoice (FAC 0210152026/0049418093)."""

import pytest

from custom_components.aguas_coimbra.tariff import BillingCycleCost, Tariff


def test_reproduces_invoice_2026_11():
    # 4 m³ over 28 days (2026-10-20 → 2026-11-17), 15 mm meter.
    assert Tariff().bill(4.0, 28) == {
        "water": 6.51,
        "sewerage": 6.48,
        "waste": 5.70,
        "taxes_trh": 0.22,
        "vat": 0.40,
        "total": 19.31,
    }


def test_bands_prorated_by_period_length():
    t = Tariff()
    # 30 days: first 5 m³ at band 1, 1 m³ at band 2.
    assert t.water_variable(6, 30) == pytest.approx(5 * 0.6184 + 0.9107)
    # 15 days: band 1 ends at 2.5 m³.
    assert t.water_variable(3, 15) == pytest.approx(2.5 * 0.6184 + 0.5 * 0.9107)
    # Deep into band 4.
    assert t.water_variable(30, 30) == pytest.approx(
        5 * 0.6184 + 10 * 0.9107 + 10 * 1.8213 + 5 * 2.7319
    )


def test_hourly_costs_add_up():
    t = Tariff()
    cycle = BillingCycleCost(t)
    hours = [100.0] * 24 * 3  # 7.2 m³ in 3 days, crosses band 1
    total = sum(cycle.hour(l) for l in hours)
    assert total == pytest.approx(3 * t.fixed_cost_per_day() + t.variable_cost(7.2))


def test_options_override():
    t = Tariff.from_options({"water_band_1": "0.7", "unrelated": 1})
    assert t.water_band_1 == 0.7
    assert t.water_band_2 == Tariff().water_band_2
