import hmac
from functools import wraps

from django.conf import settings
from django.http import JsonResponse


def api_key_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        configured_key = settings.DATA_API_KEY
        if not configured_key:
            response = JsonResponse({"detail": "API belum dikonfigurasi."}, status=503)
            response["Cache-Control"] = "no-store"
            return response

        authorization = request.headers.get("Authorization", "")
        scheme, separator, supplied_key = authorization.partition(" ")
        if (
            not separator
            or scheme.lower() != "bearer"
            or not hmac.compare_digest(supplied_key.encode("utf-8"), configured_key.encode("utf-8"))
        ):
            response = JsonResponse({"detail": "API key tidak valid."}, status=401)
            response["WWW-Authenticate"] = "Bearer"
            response["Cache-Control"] = "no-store"
            return response

        response = view_func(request, *args, **kwargs)
        response["Cache-Control"] = "no-store"
        return response

    return wrapper


def parse_pagination(request):
    try:
        limit = int(request.GET.get("limit", "50"))
        offset = int(request.GET.get("offset", "0"))
    except ValueError:
        return None

    if not 1 <= limit <= 100 or offset < 0:
        return None
    return limit, offset


def parse_active_filter(request):
    value = request.GET.get("is_active", "true").strip().lower()
    if value in {"true", "1", "yes"}:
        return True, True
    if value in {"false", "0", "no"}:
        return True, False
    if value == "all":
        return True, None
    return False, None
