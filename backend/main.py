import json
import math
import re
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Literal, Optional, Tuple

import networkx as nx
import osmnx as ox
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field


DAY_START = 0.0
DAY_END = 24.0


# ============================================================
# Runtime caches
# ============================================================

# Cache geocoding results:
#     query string -> resolved metadata
GEOCODE_CACHE = {}

# Cache OSM road networks:
#     (search_area, network_type) -> graph
GRAPH_CACHE = {}


# ============================================================
# API models
# ============================================================

class StartInput(BaseModel):
    name: str = "Current Location"
    lat: float = Field(..., description="Latitude")
    lon: float = Field(..., description="Longitude")


class DestinationInput(BaseModel):
    # name is kept for backward compatibility.
    # If omitted in future frontend versions, query will be used as display name.
    name: Optional[str] = None

    query: str = Field(
        ...,
        description="Place name or address. Example: Michigan Stadium"
    )

    # In the next frontend version these will be read-only values obtained
    # from /resolve-places when available.
    open_time: Optional[float] = Field(
        None,
        description="Opening time in decimal hours"
    )
    close_time: Optional[float] = Field(
        None,
        description="Closing time in decimal hours"
    )

    visit_duration: float = Field(1.0, description="Visit duration in hours")
    selected: bool = True

    # Optional direct coordinates.
    # If provided, backend does not need to geocode this point for routing.
    lat: Optional[float] = None
    lon: Optional[float] = None


class RealRouteRequest(BaseModel):
    start: StartInput
    destinations: List[DestinationInput]

    departure_time: float = Field(..., description="0 to 23")
    optimization_target: Literal["time", "distance"] = "time"

    # Usually "walk" for tourism.
    # OSMnx also supports "drive", "bike", etc.
    network_type: str = "walk"

    # Used only for travel-time conversion.
    speed_km_per_hour: float = 5.0

    # Geocoding hint.
    # Example: "Ann Arbor, Michigan, USA"
    search_area: str = "Ann Arbor, Michigan, USA"

    # Used only if graph_from_place fails and graph_from_point fallback is needed.
    map_margin_m: float = 3000.0


class ResolvePlaceInput(BaseModel):
    query: str
    selected: bool = True


class ResolvePlacesRequest(BaseModel):
    destinations: List[ResolvePlaceInput]
    search_area: str = "Ann Arbor, Michigan, USA"


class ResolvedPlaceOutput(BaseModel):
    query: str
    display_name: str

    lat: Optional[float] = None
    lon: Optional[float] = None

    opening_hours_raw: Optional[str] = None

    open_time: Optional[float] = None
    close_time: Optional[float] = None

    open_time_label: str = "Unknown"
    close_time_label: str = "Unknown"

    has_opening_hours: bool = False
    resolved: bool = False
    error: Optional[str] = None


class ResolvePlacesResponse(BaseModel):
    places: List[ResolvedPlaceOutput]


class ScheduleItem(BaseModel):
    name: str

    arrival_time: float
    arrival_time_string: str

    start_visit_time: Optional[float]
    start_visit_time_string: Optional[str]

    leave_time: float
    leave_time_string: str

    travel_time: float
    waiting_time: float
    distance_km: float

    is_return: bool


class RoutePointOutput(BaseModel):
    name: str
    lat: float
    lon: float


class GeometryPoint(BaseModel):
    lat: float
    lon: float


class RealRouteResponse(BaseModel):
    feasible: bool
    message: str

    route_order: List[str]
    route_points: List[RoutePointOutput]

    departure_time: Optional[float] = None
    departure_time_string: Optional[str] = None

    return_time: Optional[float] = None
    return_time_string: Optional[str] = None

    total_distance_km: Optional[float] = None

    schedule: List[ScheduleItem] = []
    geometry: List[GeometryPoint] = []


# ============================================================
# Internal models
# ============================================================

class Point:
    def __init__(
        self,
        point_id: int,
        name: str,
        lat: float,
        lon: float,
        open_time: float,
        close_time: float,
        visit_duration: float,
        is_start: bool = False
    ):
        self.id = point_id
        self.name = name
        self.lat = lat
        self.lon = lon
        self.open_time = open_time
        self.close_time = close_time
        self.visit_duration = visit_duration
        self.is_start = is_start


# ============================================================
# Time and geometry utilities
# ============================================================

def hour_to_string(t: Optional[float]) -> Optional[str]:
    if t is None:
        return None

    t = max(0.0, min(24.0, t))

    hour = int(t)
    minute = int(round((t - hour) * 60))

    if minute == 60:
        hour += 1
        minute = 0

    if hour > 24:
        hour = 24
        minute = 0

    return f"{hour:02d}:{minute:02d}"


def hour_to_ampm(t: Optional[float]) -> str:
    if t is None:
        return "Unknown"

    t = max(0.0, min(24.0, t))

    hour_24 = int(t)
    minute = int(round((t - hour_24) * 60))

    if minute == 60:
        hour_24 += 1
        minute = 0

    if hour_24 == 24:
        return "12:00 AM"

    suffix = "AM" if hour_24 < 12 else "PM"

    hour_12 = hour_24 % 12
    if hour_12 == 0:
        hour_12 = 12

    return f"{hour_12}:{minute:02d} {suffix}"


def hhmm_to_decimal_hour(hhmm: str) -> float:
    hour_str, minute_str = hhmm.split(":")
    hour = int(hour_str)
    minute = int(minute_str)

    return hour + minute / 60.0


def parse_simple_opening_hours(opening_hours_raw: Optional[str]) -> Tuple[Optional[float], Optional[float]]:
    """
    Parse a simple OSM opening_hours string.

    Supported examples:
        24/7
        09:00-17:00
        Mo-Fr 09:00-17:00
        Mo-Su 08:00-22:00
        Mo-Fr 09:00-17:00; Sa 10:00-16:00

    For complicated schedules, this returns the first time range it can find.
    """
    if not opening_hours_raw:
        return None, None

    raw = opening_hours_raw.strip()

    if raw == "24/7":
        return 0.0, 24.0

    match = re.search(r"(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})", raw)

    if not match:
        return None, None

    open_time = hhmm_to_decimal_hour(match.group(1))
    close_time = hhmm_to_decimal_hour(match.group(2))

    if close_time <= open_time:
        # Overnight hours are not handled in the current TSPTW day model.
        return None, None

    return open_time, close_time


def haversine_distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius_m = 6371000.0

    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)

    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )

    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))

    return radius_m * c


def validate_request(request: RealRouteRequest) -> Optional[str]:
    if request.departure_time < 0 or request.departure_time > 23:
        return "departure_time must be between 0 and 23."

    if request.speed_km_per_hour <= 0:
        return "speed_km_per_hour must be positive."

    selected = [d for d in request.destinations if d.selected]

    if len(selected) == 0:
        return "Select at least one destination."

    for destination in selected:
        if not destination.query.strip():
            return "Destination query cannot be empty."

        if destination.open_time is not None:
            if destination.open_time < 0 or destination.open_time > 24:
                return f"{destination.query}: open_time must be between 0 and 24."

        if destination.close_time is not None:
            if destination.close_time < 0 or destination.close_time > 24:
                return f"{destination.query}: close_time must be between 0 and 24."

        if destination.open_time is not None and destination.close_time is not None:
            if destination.close_time <= destination.open_time:
                return f"{destination.query}: close_time must be later than open_time."

        if destination.visit_duration < 0:
            return f"{destination.query}: visit_duration cannot be negative."

    return None


# ============================================================
# Geocoding and place resolving
# ============================================================

def make_full_query(query: str, search_area: str) -> str:
    full_query = query.strip()

    if search_area.strip() and "," not in full_query:
        full_query = f"{full_query}, {search_area}"

    return full_query


def nominatim_search_one(query: str) -> Dict[str, Any]:
    """
    Query Nominatim directly so that we can request extratags=1.

    This is used for:
        - lat/lon
        - display_name
        - extratags.opening_hours when available
    """
    encoded_query = urllib.parse.urlencode(
        {
            "q": query,
            "format": "jsonv2",
            "limit": 1,
            "extratags": 1
        }
    )

    url = f"https://nominatim.openstreetmap.org/search?{encoded_query}"

    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "OptTravelRoutePlanner/0.1 (local development)"
        }
    )

    with urllib.request.urlopen(request, timeout=20) as response:
        data = json.loads(response.read().decode("utf-8"))

    if not data:
        raise ValueError(f"Could not resolve place: {query}")

    return data[0]


def resolve_place(query: str, search_area: str) -> ResolvedPlaceOutput:
    full_query = make_full_query(query, search_area)
    cache_key = full_query.lower()

    if cache_key in GEOCODE_CACHE:
        cached = GEOCODE_CACHE[cache_key]
        return cached

    try:
        result = nominatim_search_one(full_query)

        lat = float(result["lat"])
        lon = float(result["lon"])
        display_name = result.get("display_name", full_query)

        extratags = result.get("extratags", {}) or {}
        opening_hours_raw = extratags.get("opening_hours")

        open_time, close_time = parse_simple_opening_hours(opening_hours_raw)

        resolved = ResolvedPlaceOutput(
            query=query,
            display_name=display_name,
            lat=lat,
            lon=lon,
            opening_hours_raw=opening_hours_raw,
            open_time=open_time,
            close_time=close_time,
            open_time_label=hour_to_ampm(open_time),
            close_time_label=hour_to_ampm(close_time),
            has_opening_hours=opening_hours_raw is not None,
            resolved=True,
            error=None
        )

        GEOCODE_CACHE[cache_key] = resolved

        return resolved

    except Exception as error:
        return ResolvedPlaceOutput(
            query=query,
            display_name=query,
            lat=None,
            lon=None,
            opening_hours_raw=None,
            open_time=None,
            close_time=None,
            open_time_label="Unknown",
            close_time_label="Unknown",
            has_opening_hours=False,
            resolved=False,
            error=str(error)
        )


def geocode_destination(destination: DestinationInput, search_area: str) -> Tuple[float, float, ResolvedPlaceOutput]:
    """
    Convert user-input place name to latitude/longitude.

    If destination.lat and destination.lon are provided, use them directly.

    Otherwise, resolve with Nominatim and cache results.
    """
    if destination.lat is not None and destination.lon is not None:
        resolved = ResolvedPlaceOutput(
            query=destination.query,
            display_name=destination.name or destination.query,
            lat=destination.lat,
            lon=destination.lon,
            opening_hours_raw=None,
            open_time=None,
            close_time=None,
            open_time_label="Unknown",
            close_time_label="Unknown",
            has_opening_hours=False,
            resolved=True,
            error=None
        )

        return destination.lat, destination.lon, resolved

    resolved = resolve_place(
        query=destination.query,
        search_area=search_area
    )

    if not resolved.resolved or resolved.lat is None or resolved.lon is None:
        raise ValueError(f"Could not resolve destination: {destination.query}. {resolved.error or ''}")

    return resolved.lat, resolved.lon, resolved


def build_points_from_request(request: RealRouteRequest) -> Tuple[Point, List[Point]]:
    start_point = Point(
        point_id=0,
        name=request.start.name,
        lat=request.start.lat,
        lon=request.start.lon,
        open_time=DAY_START,
        close_time=DAY_END,
        visit_duration=0.0,
        is_start=True
    )

    selected_destinations = [
        destination
        for destination in request.destinations
        if destination.selected
    ]

    selected_points = []

    for i, destination in enumerate(selected_destinations):
        lat, lon, resolved = geocode_destination(
            destination=destination,
            search_area=request.search_area
        )

        open_time = destination.open_time
        close_time = destination.close_time

        if open_time is None:
            open_time = resolved.open_time

        if close_time is None:
            close_time = resolved.close_time

        # Fallback if the real opening hours are unavailable.
        # This prevents routing from failing solely because OSM lacks opening_hours.
        if open_time is None:
            open_time = DAY_START

        if close_time is None:
            close_time = DAY_END

        display_name = destination.name or destination.query

        point = Point(
            point_id=i + 1,
            name=display_name,
            lat=lat,
            lon=lon,
            open_time=open_time,
            close_time=close_time,
            visit_duration=destination.visit_duration,
            is_start=False
        )

        selected_points.append(point)

    return start_point, selected_points


# ============================================================
# OSM graph loading
# ============================================================

def compute_graph_center_and_radius(
    points: List[Point],
    margin_m: float
) -> Tuple[Tuple[float, float], float]:
    mean_lat = sum(p.lat for p in points) / len(points)
    mean_lon = sum(p.lon for p in points) / len(points)

    max_distance_m = 0.0

    for point in points:
        distance_m = haversine_distance_m(
            mean_lat,
            mean_lon,
            point.lat,
            point.lon
        )

        max_distance_m = max(max_distance_m, distance_m)

    radius_m = max_distance_m + margin_m

    # Avoid tiny maps.
    radius_m = max(radius_m, 1500.0)

    # Avoid accidentally downloading a huge region.
    radius_m = min(radius_m, 30000.0)

    return (mean_lat, mean_lon), radius_m


def load_osm_graph(
    points: List[Point],
    network_type: str,
    margin_m: float,
    search_area: str
):
    """
    Load OSM road network.

    Faster strategy:
        Cache one graph per (search_area, network_type).

    This avoids downloading / building the road network every time
    the user clicks Plan Real Route.

    If graph_from_place fails, fall back to graph_from_point.
    """
    ox.settings.use_cache = True
    ox.settings.log_console = False

    cache_key = (search_area.strip().lower(), network_type)

    if cache_key in GRAPH_CACHE:
        return GRAPH_CACHE[cache_key]

    try:
        G = ox.graph_from_place(
            search_area,
            network_type=network_type,
            simplify=True
        )

        GRAPH_CACHE[cache_key] = G
        return G

    except Exception:
        center, radius_m = compute_graph_center_and_radius(
            points=points,
            margin_m=margin_m
        )

        G = ox.graph_from_point(
            center_point=center,
            dist=radius_m,
            network_type=network_type,
            simplify=True
        )

        GRAPH_CACHE[cache_key] = G
        return G


def nearest_osm_node(G, point: Point):
    """
    OSMnx nearest_nodes convention:
        X = longitude
        Y = latitude
    """
    return ox.distance.nearest_nodes(
        G,
        X=point.lon,
        Y=point.lat
    )


def min_edge_data(G, u, v) -> Dict[str, Any]:
    edge_data = G.get_edge_data(u, v)

    if edge_data is None:
        return {}

    best_data = None
    best_length = float("inf")

    for key, data in edge_data.items():
        length = data.get("length", float("inf"))

        if length < best_length:
            best_length = length
            best_data = data

    return best_data or {}


def path_length_km(G, path: List[int]) -> float:
    if not path or len(path) < 2:
        return 0.0

    total_m = 0.0

    for i in range(len(path) - 1):
        u = path[i]
        v = path[i + 1]

        data = min_edge_data(G, u, v)
        length_m = data.get("length", float("inf"))

        if math.isinf(length_m):
            return float("inf")

        total_m += length_m

    return total_m / 1000.0


def edge_geometry_points(G, u, v) -> List[Dict[str, float]]:
    data = min_edge_data(G, u, v)

    if "geometry" in data:
        coords = list(data["geometry"].coords)

        return [
            {
                "lat": float(lat),
                "lon": float(lon)
            }
            for lon, lat in coords
        ]

    return [
        {
            "lat": float(G.nodes[u]["y"]),
            "lon": float(G.nodes[u]["x"])
        },
        {
            "lat": float(G.nodes[v]["y"]),
            "lon": float(G.nodes[v]["x"])
        }
    ]


def path_to_geometry(G, path: List[int]) -> List[Dict[str, float]]:
    if not path:
        return []

    geometry = []

    for i in range(len(path) - 1):
        u = path[i]
        v = path[i + 1]

        segment = edge_geometry_points(G, u, v)

        if i > 0 and segment:
            segment = segment[1:]

        geometry.extend(segment)

    if len(path) == 1:
        node = path[0]

        geometry.append(
            {
                "lat": float(G.nodes[node]["y"]),
                "lon": float(G.nodes[node]["x"])
            }
        )

    return geometry


def build_osm_matrices(
    points: List[Point],
    G,
    speed_km_per_hour: float
):
    """
    Build:
        distance_matrix[i][j] in km
        time_matrix[i][j] in hours
        path_matrix[(i, j)] as OSM node path
        geometry_matrix[(i, j)] as lat/lon path
    """
    n = len(points)

    point_nodes = [
        nearest_osm_node(G, point)
        for point in points
    ]

    distance_matrix = [
        [0.0 for _ in range(n)]
        for _ in range(n)
    ]

    time_matrix = [
        [0.0 for _ in range(n)]
        for _ in range(n)
    ]

    path_matrix = {}
    geometry_matrix = {}

    for i in range(n):
        for j in range(n):
            if i == j:
                distance_matrix[i][j] = 0.0
                time_matrix[i][j] = 0.0
                path_matrix[(i, j)] = [point_nodes[i]]
                geometry_matrix[(i, j)] = [
                    {
                        "lat": points[i].lat,
                        "lon": points[i].lon
                    }
                ]
                continue

            source = point_nodes[i]
            target = point_nodes[j]

            try:
                path = nx.shortest_path(
                    G,
                    source=source,
                    target=target,
                    weight="length"
                )

                distance_km = path_length_km(G, path)
                travel_time_h = distance_km / speed_km_per_hour

                geometry = path_to_geometry(G, path)

            except (nx.NetworkXNoPath, nx.NodeNotFound):
                path = []
                distance_km = float("inf")
                travel_time_h = float("inf")
                geometry = []

            distance_matrix[i][j] = distance_km
            time_matrix[i][j] = travel_time_h
            path_matrix[(i, j)] = path
            geometry_matrix[(i, j)] = geometry

    return distance_matrix, time_matrix, path_matrix, geometry_matrix


# ============================================================
# Route simulation
# ============================================================

def compute_total_distance(route: List[int], distance_matrix: List[List[float]]) -> float:
    total_distance = 0.0

    for i in range(len(route) - 1):
        distance = distance_matrix[route[i]][route[i + 1]]

        if math.isinf(distance):
            return float("inf")

        total_distance += distance

    return total_distance


def simulate_route(
    route: List[int],
    points: List[Point],
    distance_matrix: List[List[float]],
    time_matrix: List[List[float]],
    start_time: float
):
    current_time = start_time
    schedule = []

    for k in range(len(route) - 1):
        current_index = route[k]
        next_index = route[k + 1]

        next_point = points[next_index]

        distance_km = distance_matrix[current_index][next_index]
        travel_time = time_matrix[current_index][next_index]

        if math.isinf(distance_km) or math.isinf(travel_time):
            return False, float("inf"), schedule

        arrival_time = current_time + travel_time

        if next_point.is_start:
            if arrival_time > DAY_END:
                return False, arrival_time, schedule

            schedule.append(
                {
                    "point": next_point,
                    "arrival_time": arrival_time,
                    "start_visit_time": None,
                    "leave_time": arrival_time,
                    "travel_time": travel_time,
                    "waiting_time": 0.0,
                    "distance_km": distance_km,
                    "is_return": True
                }
            )

            current_time = arrival_time
            continue

        start_visit_time = max(arrival_time, next_point.open_time)
        waiting_time = start_visit_time - arrival_time
        leave_time = start_visit_time + next_point.visit_duration

        if leave_time > next_point.close_time:
            return False, leave_time, schedule

        if leave_time > DAY_END:
            return False, leave_time, schedule

        schedule.append(
            {
                "point": next_point,
                "arrival_time": arrival_time,
                "start_visit_time": start_visit_time,
                "leave_time": leave_time,
                "travel_time": travel_time,
                "waiting_time": waiting_time,
                "distance_km": distance_km,
                "is_return": False
            }
        )

        current_time = leave_time

    return True, current_time, schedule


def transition_to_point(
    current_time: float,
    from_index: int,
    to_index: int,
    points: List[Point],
    distance_matrix: List[List[float]],
    time_matrix: List[List[float]]
):
    to_point = points[to_index]

    distance_km = distance_matrix[from_index][to_index]
    travel_time = time_matrix[from_index][to_index]

    if math.isinf(distance_km) or math.isinf(travel_time):
        return False, float("inf")

    arrival_time = current_time + travel_time
    start_visit_time = max(arrival_time, to_point.open_time)
    leave_time = start_visit_time + to_point.visit_duration

    if leave_time > to_point.close_time:
        return False, leave_time

    if leave_time > DAY_END:
        return False, leave_time

    return True, leave_time


# ============================================================
# DP solver: earliest return time
# ============================================================

def plan_route_min_return_time(
    points: List[Point],
    distance_matrix: List[List[float]],
    time_matrix: List[List[float]],
    start_time: float
):
    n_selected = len(points) - 1

    if n_selected == 0:
        route = [0, 0]

        feasible, return_time, schedule = simulate_route(
            route=route,
            points=points,
            distance_matrix=distance_matrix,
            time_matrix=time_matrix,
            start_time=start_time
        )

        if feasible:
            total_distance = compute_total_distance(route, distance_matrix)
            return route, return_time, schedule, total_distance

        return None, None, None, None

    full_mask = (1 << n_selected) - 1

    dp = {}
    parent = {}

    for j in range(1, n_selected + 1):
        bit = 1 << (j - 1)

        feasible, leave_time = transition_to_point(
            current_time=start_time,
            from_index=0,
            to_index=j,
            points=points,
            distance_matrix=distance_matrix,
            time_matrix=time_matrix
        )

        if feasible:
            dp[(bit, j)] = leave_time
            parent[(bit, j)] = (0, 0)

    for mask in range(1, full_mask + 1):
        for last in range(1, n_selected + 1):
            state = (mask, last)

            if state not in dp:
                continue

            current_time = dp[state]

            for nxt in range(1, n_selected + 1):
                nxt_bit = 1 << (nxt - 1)

                if mask & nxt_bit:
                    continue

                new_mask = mask | nxt_bit

                feasible, new_leave_time = transition_to_point(
                    current_time=current_time,
                    from_index=last,
                    to_index=nxt,
                    points=points,
                    distance_matrix=distance_matrix,
                    time_matrix=time_matrix
                )

                if not feasible:
                    continue

                new_state = (new_mask, nxt)

                if new_state not in dp or new_leave_time < dp[new_state]:
                    dp[new_state] = new_leave_time
                    parent[new_state] = state

    best_last = None
    best_return_time = float("inf")

    for last in range(1, n_selected + 1):
        state = (full_mask, last)

        if state not in dp:
            continue

        leave_time = dp[state]
        return_time = leave_time + time_matrix[last][0]

        if return_time <= DAY_END and return_time < best_return_time:
            best_return_time = return_time
            best_last = last

    if best_last is None:
        return None, None, None, None

    route_middle_reversed = []
    mask = full_mask
    last = best_last

    while mask != 0:
        route_middle_reversed.append(last)

        previous_mask, previous_last = parent[(mask, last)]

        mask = previous_mask
        last = previous_last

    route_middle = list(reversed(route_middle_reversed))
    route = [0] + route_middle + [0]

    feasible, return_time, schedule = simulate_route(
        route=route,
        points=points,
        distance_matrix=distance_matrix,
        time_matrix=time_matrix,
        start_time=start_time
    )

    if not feasible:
        return None, None, None, None

    total_distance = compute_total_distance(route, distance_matrix)

    return route, return_time, schedule, total_distance


# ============================================================
# DP solver: shortest distance with multi-label dominance
# ============================================================

def is_dominated_label(new_distance, new_leave_time, existing_label):
    existing_distance = existing_label["distance"]
    existing_leave_time = existing_label["leave_time"]

    distance_not_worse = existing_distance <= new_distance
    time_not_worse = existing_leave_time <= new_leave_time

    at_least_one_better = (
        existing_distance < new_distance
        or existing_leave_time < new_leave_time
    )

    return distance_not_worse and time_not_worse and at_least_one_better


def remove_dominated_labels(new_label, old_label_ids, labels):
    kept_label_ids = []

    new_distance = new_label["distance"]
    new_leave_time = new_label["leave_time"]

    for label_id in old_label_ids:
        old_label = labels[label_id]

        old_distance = old_label["distance"]
        old_leave_time = old_label["leave_time"]

        distance_not_worse = new_distance <= old_distance
        time_not_worse = new_leave_time <= old_leave_time

        at_least_one_better = (
            new_distance < old_distance
            or new_leave_time < old_leave_time
        )

        new_dominates_old = (
            distance_not_worse
            and time_not_worse
            and at_least_one_better
        )

        if not new_dominates_old:
            kept_label_ids.append(label_id)

    return kept_label_ids


def plan_route_min_distance(
    points: List[Point],
    distance_matrix: List[List[float]],
    time_matrix: List[List[float]],
    start_time: float
):
    n_selected = len(points) - 1

    if n_selected == 0:
        route = [0, 0]

        feasible, return_time, schedule = simulate_route(
            route=route,
            points=points,
            distance_matrix=distance_matrix,
            time_matrix=time_matrix,
            start_time=start_time
        )

        if feasible:
            total_distance = compute_total_distance(route, distance_matrix)
            return route, return_time, schedule, total_distance

        return None, None, None, None

    full_mask = (1 << n_selected) - 1

    state_to_label_ids = {}
    labels = {}
    next_label_id = 0

    def add_label(state, distance, leave_time, parent_id):
        nonlocal next_label_id

        old_label_ids = state_to_label_ids.get(state, [])

        for old_label_id in old_label_ids:
            old_label = labels[old_label_id]

            if is_dominated_label(
                new_distance=distance,
                new_leave_time=leave_time,
                existing_label=old_label
            ):
                return None

        new_label = {
            "state": state,
            "distance": distance,
            "leave_time": leave_time,
            "parent_id": parent_id
        }

        kept_label_ids = remove_dominated_labels(
            new_label=new_label,
            old_label_ids=old_label_ids,
            labels=labels
        )

        label_id = next_label_id
        next_label_id += 1

        labels[label_id] = new_label
        kept_label_ids.append(label_id)

        state_to_label_ids[state] = kept_label_ids

        return label_id

    for j in range(1, n_selected + 1):
        bit = 1 << (j - 1)

        feasible, leave_time = transition_to_point(
            current_time=start_time,
            from_index=0,
            to_index=j,
            points=points,
            distance_matrix=distance_matrix,
            time_matrix=time_matrix
        )

        if not feasible:
            continue

        add_label(
            state=(bit, j),
            distance=distance_matrix[0][j],
            leave_time=leave_time,
            parent_id=None
        )

    for mask in range(1, full_mask + 1):
        for last in range(1, n_selected + 1):
            state = (mask, last)

            if state not in state_to_label_ids:
                continue

            current_label_ids = list(state_to_label_ids[state])

            for label_id in current_label_ids:
                label = labels[label_id]

                current_distance = label["distance"]
                current_time = label["leave_time"]

                for nxt in range(1, n_selected + 1):
                    nxt_bit = 1 << (nxt - 1)

                    if mask & nxt_bit:
                        continue

                    new_mask = mask | nxt_bit

                    feasible, new_leave_time = transition_to_point(
                        current_time=current_time,
                        from_index=last,
                        to_index=nxt,
                        points=points,
                        distance_matrix=distance_matrix,
                        time_matrix=time_matrix
                    )

                    if not feasible:
                        continue

                    new_distance = current_distance + distance_matrix[last][nxt]

                    add_label(
                        state=(new_mask, nxt),
                        distance=new_distance,
                        leave_time=new_leave_time,
                        parent_id=label_id
                    )

    best_label_id = None
    best_return_time = None
    best_total_distance = float("inf")

    for last in range(1, n_selected + 1):
        state = (full_mask, last)

        if state not in state_to_label_ids:
            continue

        for label_id in state_to_label_ids[state]:
            label = labels[label_id]

            leave_time = label["leave_time"]
            distance_so_far = label["distance"]

            return_time = leave_time + time_matrix[last][0]

            if return_time > DAY_END:
                continue

            total_distance = distance_so_far + distance_matrix[last][0]

            better_distance = total_distance < best_total_distance

            same_distance_but_earlier = (
                math.isclose(total_distance, best_total_distance)
                and (
                    best_return_time is None
                    or return_time < best_return_time
                )
            )

            if better_distance or same_distance_but_earlier:
                best_total_distance = total_distance
                best_return_time = return_time
                best_label_id = label_id

    if best_label_id is None:
        return None, None, None, None

    route_middle_reversed = []
    current_label_id = best_label_id

    while current_label_id is not None:
        label = labels[current_label_id]
        _, last = label["state"]

        route_middle_reversed.append(last)

        current_label_id = label["parent_id"]

    route_middle = list(reversed(route_middle_reversed))
    route = [0] + route_middle + [0]

    feasible, return_time, schedule = simulate_route(
        route=route,
        points=points,
        distance_matrix=distance_matrix,
        time_matrix=time_matrix,
        start_time=start_time
    )

    if not feasible:
        return None, None, None, None

    total_distance = compute_total_distance(route, distance_matrix)

    return route, return_time, schedule, total_distance


# ============================================================
# Response builder
# ============================================================

def build_full_route_geometry(route, geometry_matrix):
    full_geometry = []

    for i in range(len(route) - 1):
        segment = geometry_matrix[(route[i], route[i + 1])]

        if i > 0 and segment:
            segment = segment[1:]

        full_geometry.extend(segment)

    return full_geometry


def build_response(
    feasible: bool,
    message: str,
    route,
    return_time,
    schedule,
    points,
    total_distance,
    geometry_matrix,
    departure_time
):
    if not feasible:
        return RealRouteResponse(
            feasible=False,
            message=message,
            route_order=[],
            route_points=[],
            departure_time=departure_time,
            departure_time_string=hour_to_string(departure_time),
            return_time=None,
            return_time_string=None,
            total_distance_km=None,
            schedule=[],
            geometry=[]
        )

    route_order = [
        points[index].name
        for index in route
    ]

    route_points = [
        RoutePointOutput(
            name=point.name,
            lat=point.lat,
            lon=point.lon
        )
        for point in points
    ]

    response_schedule = []

    for item in schedule:
        point = item["point"]

        response_schedule.append(
            ScheduleItem(
                name=point.name,
                arrival_time=item["arrival_time"],
                arrival_time_string=hour_to_string(item["arrival_time"]),
                start_visit_time=item["start_visit_time"],
                start_visit_time_string=hour_to_string(item["start_visit_time"]),
                leave_time=item["leave_time"],
                leave_time_string=hour_to_string(item["leave_time"]),
                travel_time=item["travel_time"],
                waiting_time=item["waiting_time"],
                distance_km=item["distance_km"],
                is_return=item["is_return"]
            )
        )

    full_geometry = build_full_route_geometry(
        route=route,
        geometry_matrix=geometry_matrix
    )

    return RealRouteResponse(
        feasible=True,
        message=message,
        route_order=route_order,
        route_points=route_points,
        departure_time=departure_time,
        departure_time_string=hour_to_string(departure_time),
        return_time=return_time,
        return_time_string=hour_to_string(return_time),
        total_distance_km=total_distance,
        schedule=response_schedule,
        geometry=[
            GeometryPoint(lat=item["lat"], lon=item["lon"])
            for item in full_geometry
        ]
    )


# ============================================================
# Main solver
# ============================================================

def solve_real_route(request: RealRouteRequest) -> RealRouteResponse:
    validation_error = validate_request(request)

    if validation_error:
        return RealRouteResponse(
            feasible=False,
            message=validation_error,
            route_order=[],
            route_points=[],
            departure_time=request.departure_time,
            departure_time_string=hour_to_string(request.departure_time),
            return_time=None,
            return_time_string=None,
            total_distance_km=None,
            schedule=[],
            geometry=[]
        )

    try:
        start_point, selected_points = build_points_from_request(request)
        points = [start_point] + selected_points

        G = load_osm_graph(
            points=points,
            network_type=request.network_type,
            margin_m=request.map_margin_m,
            search_area=request.search_area
        )

        (
            distance_matrix,
            time_matrix,
            path_matrix,
            geometry_matrix
        ) = build_osm_matrices(
            points=points,
            G=G,
            speed_km_per_hour=request.speed_km_per_hour
        )

        if request.optimization_target == "time":
            route, return_time, schedule, total_distance = plan_route_min_return_time(
                points=points,
                distance_matrix=distance_matrix,
                time_matrix=time_matrix,
                start_time=request.departure_time
            )

        else:
            route, return_time, schedule, total_distance = plan_route_min_distance(
                points=points,
                distance_matrix=distance_matrix,
                time_matrix=time_matrix,
                start_time=request.departure_time
            )

        if route is None:
            return build_response(
                feasible=False,
                message="No feasible route found. Change the time windows or remove one destination.",
                route=None,
                return_time=None,
                schedule=None,
                points=points,
                total_distance=None,
                geometry_matrix={},
                departure_time=request.departure_time
            )

        return build_response(
            feasible=True,
            message="Feasible real-map route found.",
            route=route,
            return_time=return_time,
            schedule=schedule,
            points=points,
            total_distance=total_distance,
            geometry_matrix=geometry_matrix,
            departure_time=request.departure_time
        )

    except Exception as error:
        return RealRouteResponse(
            feasible=False,
            message=f"Backend error: {str(error)}",
            route_order=[],
            route_points=[],
            departure_time=request.departure_time,
            departure_time_string=hour_to_string(request.departure_time),
            return_time=None,
            return_time_string=None,
            total_distance_km=None,
            schedule=[],
            geometry=[]
        )


# ============================================================
# FastAPI app
# ============================================================

app = FastAPI(
    title="Real-Map Time-Window Route Planner API",
    description="FastAPI backend for real-map TSPTW route planning using OSMnx and NetworkX.",
    version="3.0.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def root():
    return {
        "message": "Real-map route planner API is running.",
        "docs": "/docs",
        "geocode_cache_size": len(GEOCODE_CACHE),
        "graph_cache_size": len(GRAPH_CACHE)
    }


@app.post("/resolve-places", response_model=ResolvePlacesResponse)
def resolve_places(request: ResolvePlacesRequest):
    resolved_places = []

    for destination in request.destinations:
        if not destination.selected:
            continue

        resolved = resolve_place(
            query=destination.query,
            search_area=request.search_area
        )

        resolved_places.append(resolved)

    return ResolvePlacesResponse(
        places=resolved_places
    )


@app.post("/plan-route", response_model=RealRouteResponse)
def plan_route(request: RealRouteRequest):
    return solve_real_route(request)