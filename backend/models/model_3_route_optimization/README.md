# Model 3: VROOM + OpenRouteService

This integration uses the registered routing adapter in `app/services/ai/routing` and the hosted VROOM optimization service provided by OpenRouteService. No serialized ML artifact is required.

Configure `ORS_API_KEY` in the backend environment. The default endpoint is `https://api.heigit.org/vroom/v0`; override it with `ORS_VROOM_URL` for a compatible VROOM endpoint. The key is used only by the backend and is never sent to the React client.

Suppliers configure up to three active vehicles with weight capacity (kg) and volume capacity (liters). Route planning considers the supplier's accepted orders, the supplier's saved profile location as each vehicle's start/end, and restaurant coordinates as delivery stops. Capacity dimensions are converted conservatively to integer milligrams and microliters for VROOM. Supported order units are kg/g/mg/tonne and L/ml; unknown units or missing restaurant locations are reported as unassigned rather than being combined unsafely.

The hosted optimizer currently limits requests to three vehicles and fifty accepted deliveries. Each delivery date is optimized independently. Route plans and per-order vehicle assignments are stored in the additive `delivery_route_plans` and `delivery_route_assignments` tables. Existing order, supplier, and restaurant rows are not rewritten.
