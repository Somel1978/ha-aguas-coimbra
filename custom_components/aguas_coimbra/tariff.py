"""Águas de Coimbra domestic tariff (water + sewerage + waste + TRH + VAT).

Reproduces the invoice lines. Band limits are per 30 days and are prorated
to the billing period's length, as the invoice does ("[0 - 5] ... em 28 dias").
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any

BASE_DAYS = 30
BAND_LIMITS_M3 = (5.0, 15.0, 25.0)  # per 30 days; 4th band is open-ended


@dataclass(frozen=True, slots=True)
class Tariff:
    """Prices in €; defaults are the 2026 general domestic tariff."""

    water_band_1: float = 0.6184  # €/m³, 0–5 m³
    water_band_2: float = 0.9107  # €/m³, 5–15 m³
    water_band_3: float = 1.8213  # €/m³, 15–25 m³
    water_band_4: float = 2.7319  # €/m³, > 25 m³
    water_fixed_day: float = 0.1442  # €/day, meter up to 25 mm
    sewer_variable_pct: float = 114.46  # % of the water variable charge
    sewer_fixed_day: float = 0.1302
    waste_variable_m3: float = 0.5998
    waste_fixed_day: float = 0.0992
    waste_mgmt_fee_m3: float = 0.13  # Taxa de Gestão de Resíduos
    trh_water_m3: float = 0.0353
    trh_sewer_m3: float = 0.0206
    vat_water_pct: float = 6.0  # on water fixed + variable + TRH water

    @classmethod
    def from_options(cls, options: dict[str, Any]) -> Tariff:
        names = {f.name for f in fields(cls)}
        return cls(**{k: float(v) for k, v in options.items() if k in names})

    def as_dict(self) -> dict[str, float]:
        return asdict(self)

    def water_variable(self, m3: float, days: float = BASE_DAYS) -> float:
        """Banded water charge for m3 used over a period of `days`."""
        scale = days / BASE_DAYS
        prices = (self.water_band_1, self.water_band_2, self.water_band_3, self.water_band_4)
        total, lower = 0.0, 0.0
        for i, price in enumerate(prices):
            upper = BAND_LIMITS_M3[i] * scale if i < len(BAND_LIMITS_M3) else float("inf")
            if m3 > lower:
                total += (min(m3, upper) - lower) * price
            lower = upper
        return total

    def variable_cost(self, m3: float, days: float = BASE_DAYS) -> float:
        """Everything that depends on volume, VAT included."""
        water = self.water_variable(m3, days)
        vat = self.vat_water_pct / 100
        return (
            water * (1 + vat)
            + water * self.sewer_variable_pct / 100
            + m3 * (self.waste_variable_m3 + self.waste_mgmt_fee_m3)
            + m3 * self.trh_water_m3 * (1 + vat)
            + m3 * self.trh_sewer_m3
        )

    def fixed_cost_per_day(self) -> float:
        """Daily availability charges, VAT included."""
        vat = self.vat_water_pct / 100
        return self.water_fixed_day * (1 + vat) + self.sewer_fixed_day + self.waste_fixed_day

    def bill(self, m3: float, days: int) -> dict[str, float]:
        """Invoice-style breakdown, each line rounded like the invoice."""
        water_var = round(self.water_variable(m3, days), 2)
        water_fixed = round(days * self.water_fixed_day, 2)
        sewer_var = round(water_var * self.sewer_variable_pct / 100, 2)
        sewer_fixed = round(days * self.sewer_fixed_day, 2)
        waste = (
            round(m3 * self.waste_variable_m3, 2)
            + round(days * self.waste_fixed_day, 2)
            + round(m3 * self.waste_mgmt_fee_m3, 2)
        )
        trh_water = round(m3 * self.trh_water_m3, 2)
        trh_sewer = round(m3 * self.trh_sewer_m3, 2)
        vat = round((water_var + water_fixed + trh_water) * self.vat_water_pct / 100, 2)
        lines = {
            "water": round(water_var + water_fixed, 2),
            "sewerage": round(sewer_var + sewer_fixed, 2),
            "waste": round(waste, 2),
            "taxes_trh": round(trh_water + trh_sewer, 2),
            "vat": vat,
        }
        lines["total"] = round(sum(lines.values()), 2)
        return lines


@dataclass(slots=True)
class BillingCycleCost:
    """Turns hourly volumes into hourly cost, with bands resetting per cycle."""

    tariff: Tariff
    used_m3: float = 0.0
    _per_hour_fixed: float = field(init=False)

    def __post_init__(self) -> None:
        self._per_hour_fixed = self.tariff.fixed_cost_per_day() / 24

    def reset(self) -> None:
        self.used_m3 = 0.0

    def hour(self, liters: float) -> float:
        """Cost of one hour: its share of the daily charges plus the marginal
        banded cost of the litres used (bands sized for a 30-day cycle)."""
        before = self.used_m3
        self.used_m3 = max(0.0, before + liters / 1000)
        variable = self.tariff.variable_cost(self.used_m3) - self.tariff.variable_cost(before)
        return self._per_hour_fixed + variable
