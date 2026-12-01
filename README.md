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

## Sensors

| Sensor | Meaning |
|---|---|
| Last reading time | Timestamp of the newest reading the portal has published |
| Last reading | Litres in that newest interval |
| Yesterday | Litres used yesterday (local time) |
| Last 7 days | Litres over the 7 full days before today |
| This month | Litres so far this month (as far as the portal has published) |

## Troubleshooting

- **Password changed:** Home Assistant asks you to sign in again (Repairs / the integration card).
- **Download diagnostics** from the device page; credentials and CIL are redacted. It includes the latest raw reading, which helps if the portal changes its format.
- Debug logs: **Settings → Devices & services → Águas de Coimbra → ⋮ → Enable debug logging**.

## Credits

The portal endpoints were first worked out in [jopedroliveira/homeassistant-aguas-de-coimbra](https://github.com/jopedroliveira/homeassistant-aguas-de-coimbra). This is an independent rewrite for current Home Assistant releases. It is unofficial and not affiliated with Águas de Coimbra.
