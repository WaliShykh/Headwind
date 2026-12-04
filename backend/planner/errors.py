class AppError(Exception):
    status = 500
    code = "INTERNAL"
    message = "Something went wrong."

    def __init__(self, message: str | None = None, details: dict | None = None):
        super().__init__(message or self.message)
        self.message = message or self.message
        self.details = details


class RouteNotFound(AppError):
    status = 422
    code = "ROUTE_NOT_FOUND"
    message = "No drivable route was found between these places. Try points closer to a road."


class RoutingUnavailable(AppError):
    status = 502
    code = "ROUTING_UNAVAILABLE"
    message = "Truck routing is unavailable right now. Please try again shortly."


class WeatherUnavailable(AppError):
    status = 502
    code = "WEATHER_UNAVAILABLE"
    message = "The weather service is unavailable right now. Please try again shortly."


class WeatherRateLimited(AppError):
    status = 503
    code = "WEATHER_RATE_LIMITED"
    message = "The free weather service's per-minute quota is used up. Please try again in a minute."
    retry_after = 60


class GeocoderUnavailable(AppError):
    status = 502
    code = "GEOCODER_UNAVAILABLE"
    message = "Place search is unavailable right now."


class PlannerBusy(AppError):
    status = 503
    code = "BUSY"
    message = "The planner is busy with other trips. Try again in a few seconds."
    retry_after = 5


class PlanTimeout(AppError):
    status = 504
    code = "PLAN_TIMEOUT"
    message = "Planning this trip took too long. Try again in a moment."


class UpstreamError(Exception):
    def __init__(self, provider: str, reason: str, status: int | None = None, body: dict | None = None):
        super().__init__(f"{provider}: {reason}")
        self.provider = provider
        self.reason = reason
        self.status = status
        self.body = body or {}
