# Águas de Coimbra for Home Assistant

Brings your water consumption from the [Águas de Coimbra digital portal](https://bdigital.aguasdecoimbra.pt) into Home Assistant, including the **Energy dashboard**, with every litre booked in the hour it was actually used.

Requires Home Assistant 2025.11 or newer.

## Install (HACS)

1. HACS → ⋮ → **Custom repositories** → add `https://github.com/Somel1978/ha-aguas-coimbra`, category **Integration**.
2. Download **Águas de Coimbra**, then restart Home Assistant.
3. **Settings → Devices & services → Add integration → Águas de Coimbra**.
4. Enter your portal email and password. The contract and the meter are found automatically; if there are several, you pick one. (If you type a meter number, use the serial printed on the meter, e.g. `21IA093332`, not the client number.)

## Energy dashboard

**Settings → Dashboards → Energy → Water consumption → Add water source**, then pick
**Águas de Coimbra ‹meter› consumption** (statistic `aguas_coimbra:‹meter›_water_consumption`).

That entry is not a sensor. The portal publishes readings hours late, so a sensor would book the water at the moment Home Assistant fetched it. Instead the integration writes hourly statistics stamped with each reading's own time, as Home Assistant's official utility integrations do. On first setup it imports the last 90 days. On every poll (every 30 minutes) it rewrites the last 3 days, so readings the portal publishes late or corrects still land in the right hour. Negative readings (meter corrections) are kept, so the running total matches the portal.

## Cost

The integration also writes an hourly **cost** history (`aguas_coimbra:‹meter›_water_cost`, in €). It uses the Águas de Coimbra tariff (water, sewerage, waste, TRH and 6 % VAT on the water part), and the price bands reset at each bill reading. In the Energy dashboard's water source, pick it under *Use an entity tracking the total costs*.

The calculator reproduces the invoice line for line, and a test pins it to a real bill. Prices default to the 2026 general domestic tariff. When they change, update them in **Configure** on the integration card. Limitations: the portal only reports the latest bill date, so older periods are assumed to be 30 days long, and the social and large-family tariffs aren't modelled (adjust the band prices in Configure if one applies to you).

## Sensors

| Sensor | Meaning |
|---|---|
| Last reading time | Timestamp of the newest reading the portal has published |
| Last reading | Litres in that newest interval |
| Yesterday | Litres used yesterday (local time) |
| Last 7 days | Litres over the 7 full days before today |
| This month | Litres so far this month (as far as the portal has published) |
| Meter reading | The register on the meter (m³), as the portal last read it; compare with your bill |
| Billing period consumption | Litres since the last bill reading; attributes show the next reading window |
| Billing period cost | Estimated bill so far for this period, with an invoice-style breakdown in the attributes |

## Troubleshooting

- **Password changed:** Home Assistant asks you to sign in again (Repairs / the integration card).
- **Download diagnostics** from the device page; credentials and CIL are redacted. It includes the latest raw reading, which helps if the portal changes its format.
- Debug logs: **Settings → Devices & services → Águas de Coimbra → ⋮ → Enable debug logging**.

## Credits

The portal endpoints were first worked out in [jopedroliveira/homeassistant-aguas-de-coimbra](https://github.com/jopedroliveira/homeassistant-aguas-de-coimbra). This is an independent rewrite for current Home Assistant releases. It is unofficial and not affiliated with Águas de Coimbra.
