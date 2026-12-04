from django.http import JsonResponse
from django.urls import include, path


def api_not_found(request, *args, **kwargs):
    return JsonResponse(
        {"error": {"code": "NOT_FOUND", "message": "Not found.", "request_id": getattr(request, "request_id", "-")}},
        status=404,
    )


urlpatterns = [
    path("api/", include("planner.api.urls")),
    path("api/<path:rest>", api_not_found),
]


def server_error(request, *args, **kwargs):
    return JsonResponse(
        {
            "error": {
                "code": "INTERNAL",
                "message": "Something went wrong. Quote the request id if you report this.",
                "request_id": getattr(request, "request_id", "-"),
            }
        },
        status=500,
    )


handler404 = api_not_found
handler500 = server_error
