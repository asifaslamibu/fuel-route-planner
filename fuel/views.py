import json
from urllib.parse import urlencode

from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.csrf import csrf_exempt

from .services.geocode import GeocodeError
from .services.optimizer import NoFeasiblePlan
from .services.planner import build_trip
from .services.routing import NoRouteError, RoutingError

PLANNING_ERRORS = (ValueError, GeocodeError, RoutingError, NoFeasiblePlan)


def read_params(request):
    params = dict(request.GET.items())
    if request.method == "POST":
        if request.content_type == "application/json":
            try:
                params.update(json.loads(request.body or b"{}"))
            except ValueError:
                raise ValueError("Request body is not valid JSON.")
        else:
            params.update(request.POST.items())
    return params


def plan_from_request(request):
    params = read_params(request)
    start = str(params.get("start", "")).strip()
    finish = str(params.get("finish", "")).strip()
    if not start or not finish:
        raise ValueError("Both 'start' and 'finish' are required, e.g. start=Chicago, IL&finish=Dallas, TX")

    start_full = str(params.get("start_full", "")).lower() in {"1", "true", "yes", "on"}

    corridor = params.get("corridor_miles")
    corridor = float(corridor) if corridor not in (None, "") else None
    if corridor is not None and not 0.5 <= corridor <= 25:
        raise ValueError("corridor_miles must be between 0.5 and 25.")

    args = {"start": start, "finish": finish, "start_full": start_full}
    return args, build_trip(start, finish, start_full=start_full, corridor_miles=corridor)


def error_status(exc):
    if isinstance(exc, (NoFeasiblePlan, NoRouteError)):
        return 422
    if isinstance(exc, RoutingError):
        return 502
    return 400


@method_decorator(csrf_exempt, name="dispatch")
class RouteAPIView(View):
    def get(self, request):
        try:
            args, trip = plan_from_request(request)
        except PLANNING_ERRORS as exc:
            return JsonResponse({"error": str(exc)}, status=error_status(exc))

        query = urlencode({k: v for k, v in args.items() if v})
        trip["map_url"] = request.build_absolute_uri(f"{reverse('route-map')}?{query}")
        return JsonResponse(trip)

    post = get


class RouteMapView(View):
    def get(self, request):
        if not request.GET.get("start") and not request.GET.get("finish"):
            return render(request, "fuel/map.html")
        try:
            args, trip = plan_from_request(request)
        except PLANNING_ERRORS as exc:
            return render(request, "fuel/map.html", {"error": str(exc)}, status=error_status(exc))
        return render(request, "fuel/map.html", {"trip": trip, "args": args})
