import json
from urllib.parse import urlencode

from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator

from .services.geocode import GeocodeError
from .services.optimizer import NoFeasiblePlan
from .services.planner import build_trip
from .services.routing import RoutingError

TRUTHY = {"1", "true", "yes", "on"}


def _params(request):
    """Accept query params (GET) or a JSON / form body (POST)."""
    data = dict(request.GET.items())
    if request.method == "POST":
        if request.content_type == "application/json":
            try:
                data.update(json.loads(request.body or b"{}"))
            except ValueError:
                raise ValueError("Request body is not valid JSON.")
        else:
            data.update(request.POST.items())
    return data


def _run(request):
    p = _params(request)
    start, finish = str(p.get("start", "")).strip(), str(p.get("finish", "")).strip()
    if not start or not finish:
        raise ValueError("Both 'start' and 'finish' are required, e.g. "
                         "start=Chicago, IL&finish=Los Angeles, CA")
    start_full = str(p.get("start_full", "")).lower() in TRUTHY
    corridor = p.get("corridor_miles")
    corridor = float(corridor) if corridor not in (None, "") else None
    if corridor is not None and not (0.5 <= corridor <= 25):
        raise ValueError("corridor_miles must be between 0.5 and 25.")
    return {"start": start, "finish": finish, "start_full": start_full}, build_trip(
        start, finish, start_full=start_full, corridor_miles=corridor)


def _error(exc):
    status = 502 if isinstance(exc, RoutingError) else (
        422 if isinstance(exc, NoFeasiblePlan) else 400)
    return JsonResponse({"error": str(exc)}, status=status)


@method_decorator(csrf_exempt, name="dispatch")
class RouteAPIView(View):
    """GET/POST /api/route/?start=...&finish=... -> JSON plan."""

    def get(self, request):
        try:
            args, trip = _run(request)
        except (ValueError, GeocodeError, RoutingError, NoFeasiblePlan) as exc:
            return _error(exc)
        trip = {**trip, "map_url": request.build_absolute_uri(
            reverse("route-map") + "?" + urlencode({k: v for k, v in args.items() if v}))}
        return JsonResponse(trip)

    post = get


class RouteMapView(View):
    """GET /api/route/map/?start=...&finish=... -> interactive HTML map."""

    def get(self, request):
        try:
            args, trip = _run(request)
        except (ValueError, GeocodeError, RoutingError, NoFeasiblePlan) as exc:
            return render(request, "fuel/map.html", {"error": str(exc)}, status=400)
        return render(request, "fuel/map.html", {"trip": trip, "args": args})
