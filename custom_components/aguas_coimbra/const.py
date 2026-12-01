"""Constants for the Águas de Coimbra integration."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "aguas_coimbra"

BASE_URL: Final = "https://bdigital.aguasdecoimbra.pt/uPortal2/coimbra"
# Public key the portal's own web app sends with every request.
API_KEY: Final = "fj894y82-h351-5f11-89f3-u2389ru893n1"

ENDPOINT_LOGIN: Final = f"{BASE_URL}/login"
ENDPOINT_SUBSCRIPTIONS: Final = f"{BASE_URL}/Subscription/listSubscriptions"
ENDPOINT_CONSUMPTION: Final = f"{BASE_URL}/History/consumo/carga"
ENDPOINT_METERS: Final = f"{BASE_URL}/leituras/getContadores"

# Fallbacks; the real codes come from the meter list (getContadores).
PRODUCT_CODE: Final = "AG"  # Água
BRAND_CODE: Final = "AF"

CONF_METER_NUMBER: Final = "meter_number"
CONF_SUBSCRIPTION_ID: Final = "subscription_id"

# The portal publishes readings with a delay, so polling faster gains nothing.
UPDATE_INTERVAL: Final = timedelta(minutes=30)
# History pulled on the first run (and whenever no statistics exist yet).
INITIAL_HISTORY_DAYS: Final = 90
# Hours already imported are rewritten for this long, so readings the portal
# publishes late (or corrects) still land in the right hour.
RESYNC_WINDOW: Final = timedelta(days=3)
# Readings kept in memory for the period sensors.
SENSOR_HISTORY_DAYS: Final = 70  # covers the current and previous billing cycle

REQUEST_TIMEOUT: Final = 30
