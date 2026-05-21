import { useEffect, useRef, useState } from "react";
import axios from "axios";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import "./App.css";

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";

const PLAN_ROUTE_API_URL = `${API_BASE_URL}/plan-route`;
const RESOLVE_PLACES_API_URL = `${API_BASE_URL}/resolve-places`;

const initialDestinations = [
  {
    query: "Michigan Stadium",
    selected: true,
    visit_duration: 1.5,
    resolved: false,
    display_name: "",
    lat: null,
    lon: null,
    opening_hours_raw: null,
    open_time: null,
    close_time: null,
    open_time_label: "Unknown",
    close_time_label: "Unknown"
  },
  {
    query: "Kerrytown Ann Arbor",
    selected: true,
    visit_duration: 1,
    resolved: false,
    display_name: "",
    lat: null,
    lon: null,
    opening_hours_raw: null,
    open_time: null,
    close_time: null,
    open_time_label: "Unknown",
    close_time_label: "Unknown"
  },
  {
    query: "University of Michigan Museum of Art",
    selected: true,
    visit_duration: 1,
    resolved: false,
    display_name: "",
    lat: null,
    lon: null,
    opening_hours_raw: null,
    open_time: null,
    close_time: null,
    open_time_label: "Unknown",
    close_time_label: "Unknown"
  }
];

function createNumberedIcon(label, className) {
  return L.divIcon({
    className: "custom-marker-wrapper",
    html: `<div class="${className}">${label}</div>`,
    iconSize: [28, 28],
    iconAnchor: [14, 14]
  });
}

function createArrowIcon(angleDeg) {
  return L.divIcon({
    className: "custom-arrow-wrapper",
    html: `<div class="route-arrow" style="transform: rotate(${angleDeg}deg);"></div>`,
    iconSize: [22, 22],
    iconAnchor: [11, 11]
  });
}

function isValidLatLon(lat, lon) {
  return (
    lat !== undefined &&
    lon !== undefined &&
    lat !== null &&
    lon !== null &&
    lat !== "" &&
    lon !== "" &&
    !Number.isNaN(Number(lat)) &&
    !Number.isNaN(Number(lon)) &&
    Number(lat) >= -90 &&
    Number(lat) <= 90 &&
    Number(lon) >= -180 &&
    Number(lon) <= 180
  );
}

function getBearingDeg(fromPoint, toPoint) {
  const lat1 = Number(fromPoint.lat) * Math.PI / 180;
  const lat2 = Number(toPoint.lat) * Math.PI / 180;
  const dLon = (Number(toPoint.lon) - Number(fromPoint.lon)) * Math.PI / 180;

  const y = Math.sin(dLon) * Math.cos(lat2);
  const x =
    Math.cos(lat1) * Math.sin(lat2) -
    Math.sin(lat1) * Math.cos(lat2) * Math.cos(dLon);

  const bearing = Math.atan2(y, x) * 180 / Math.PI;

  return (bearing + 360) % 360;
}

function addRouteArrows(layerGroup, geometry) {
  if (!geometry || geometry.length < 2) {
    return;
  }

  const arrowCount = Math.min(8, Math.max(2, Math.floor(geometry.length / 45)));

  for (let k = 1; k <= arrowCount; k++) {
    const index = Math.floor((k * geometry.length) / (arrowCount + 1));

    if (index <= 0 || index >= geometry.length) {
      continue;
    }

    const previous = geometry[index - 1];
    const current = geometry[index];

    if (
      !isValidLatLon(previous.lat, previous.lon) ||
      !isValidLatLon(current.lat, current.lon)
    ) {
      continue;
    }

    const angleDeg = getBearingDeg(previous, current);

    L.marker([current.lat, current.lon], {
      icon: createArrowIcon(angleDeg),
      interactive: false
    }).addTo(layerGroup);
  }
}

function RealMap({ startPoint, destinations, result, isLoading }) {
  const mapElementRef = useRef(null);
  const mapRef = useRef(null);
  const layerGroupRef = useRef(null);

  useEffect(() => {
    if (!mapElementRef.current || mapRef.current) {
      return;
    }

    const startLat = Number(startPoint.lat);
    const startLon = Number(startPoint.lon);

    const initialCenter = isValidLatLon(startLat, startLon)
      ? [startLat, startLon]
      : [42.276618, -83.738224];

    mapRef.current = L.map(mapElementRef.current, {
      zoomControl: true
    }).setView(initialCenter, 14);

    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: "&copy; OpenStreetMap contributors"
    }).addTo(mapRef.current);

    layerGroupRef.current = L.layerGroup().addTo(mapRef.current);
  }, [startPoint.lat, startPoint.lon]);

  useEffect(() => {
    if (!mapRef.current || !layerGroupRef.current) {
      return;
    }

    const map = mapRef.current;
    const layerGroup = layerGroupRef.current;

    layerGroup.clearLayers();

    const bounds = [];

    const startLat = Number(startPoint.lat);
    const startLon = Number(startPoint.lon);

    if (isValidLatLon(startLat, startLon)) {
      const startLatLng = [startLat, startLon];
      bounds.push(startLatLng);

      L.marker(startLatLng, {
        icon: createNumberedIcon("S", "marker-start")
      })
        .bindPopup(`<b>${startPoint.name}</b><br/>Start Point`)
        .addTo(layerGroup);
    }

    if (result && result.feasible && Array.isArray(result.route_points)) {
      result.route_points.forEach((point, index) => {
        if (!isValidLatLon(point.lat, point.lon)) {
          return;
        }

        const latLng = [Number(point.lat), Number(point.lon)];
        bounds.push(latLng);

        const label = index === 0 ? "S" : String(index);

        L.marker(latLng, {
          icon: createNumberedIcon(
            label,
            index === 0 ? "marker-start" : "marker-stop"
          )
        })
          .bindPopup(`<b>${point.name}</b>`)
          .addTo(layerGroup);
      });
    } else {
      destinations.forEach((destination, index) => {
        if (!destination.selected) {
          return;
        }

        if (!isValidLatLon(destination.lat, destination.lon)) {
          return;
        }

        const latLng = [Number(destination.lat), Number(destination.lon)];
        bounds.push(latLng);

        L.marker(latLng, {
          icon: createNumberedIcon(String(index + 1), "marker-stop")
        })
          .bindPopup(`<b>${destination.query}</b>`)
          .addTo(layerGroup);
      });
    }

    if (
      result &&
      result.feasible &&
      Array.isArray(result.geometry) &&
      result.geometry.length > 0
    ) {
      const routeLatLngs = result.geometry
        .filter((point) => isValidLatLon(point.lat, point.lon))
        .map((point) => [Number(point.lat), Number(point.lon)]);

      routeLatLngs.forEach((latLng) => bounds.push(latLng));

      if (routeLatLngs.length > 1) {
        L.polyline(routeLatLngs, {
          color: "black",
          weight: 3,
          opacity: 0.9
        }).addTo(layerGroup);

        addRouteArrows(layerGroup, result.geometry);
      }
    }

    if (bounds.length > 1) {
      map.fitBounds(bounds, {
        padding: [40, 40]
      });
    } else if (bounds.length === 1) {
      map.setView(bounds[0], 14);
    }
  }, [startPoint, destinations, result]);

  return (
    <div className="map-card">
      <div className="map-header">
        <h3>Real Map Route</h3>
        <p>OpenStreetMap display using backend-generated real road geometry.</p>
      </div>

      <div className="map-wrapper">
        <div ref={mapElementRef} className="leaflet-map" />

        {isLoading && (
          <div className="map-loading-overlay">
            <div className="spinner"></div>
            <div className="loading-text">
              Computing real road route...
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function App() {
  const [startPoint, setStartPoint] = useState({
    name: "Current Location",
    lat: 42.276618,
    lon: -83.738224
  });

  const [destinations, setDestinations] = useState(initialDestinations);
  const [departureTime, setDepartureTime] = useState(9);
  const [speed, setSpeed] = useState(5);
  const [optimizationTarget, setOptimizationTarget] = useState("time");
  const [networkType, setNetworkType] = useState("walk");
  const [searchArea, setSearchArea] = useState("Ann Arbor, Michigan, USA");
  const [mapMarginM, setMapMarginM] = useState(3000);

  const [result, setResult] = useState(null);
  const [errorMessage, setErrorMessage] = useState("");
  const [locationStatus, setLocationStatus] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [isResolving, setIsResolving] = useState(false);

  const updateStartPoint = (field, value) => {
    setStartPoint({
      ...startPoint,
      [field]: field === "name" ? value : Number(value)
    });
  };

  const updateDestination = (index, field, value) => {
    const newDestinations = [...destinations];

    newDestinations[index] = {
      ...newDestinations[index],
      [field]:
        field === "query" || field === "selected"
          ? value
          : Number(value)
    };

    if (field === "query") {
      newDestinations[index].resolved = false;
      newDestinations[index].display_name = "";
      newDestinations[index].lat = null;
      newDestinations[index].lon = null;
      newDestinations[index].opening_hours_raw = null;
      newDestinations[index].open_time = null;
      newDestinations[index].close_time = null;
      newDestinations[index].open_time_label = "Unknown";
      newDestinations[index].close_time_label = "Unknown";
    }

    setDestinations(newDestinations);
  };

  const addDestination = () => {
    setDestinations([
      ...destinations,
      {
        query: "New Place",
        selected: true,
        visit_duration: 1,
        resolved: false,
        display_name: "",
        lat: null,
        lon: null,
        opening_hours_raw: null,
        open_time: null,
        close_time: null,
        open_time_label: "Unknown",
        close_time_label: "Unknown"
      }
    ]);
  };

  const deleteDestination = (index) => {
    const newDestinations = destinations.filter((_, i) => i !== index);
    setDestinations(newDestinations);
  };

  const useMyLocation = () => {
    setErrorMessage("");
    setLocationStatus("Requesting location permission...");

    if (!navigator.geolocation) {
      setLocationStatus("");
      setErrorMessage("Geolocation is not supported by this browser.");
      return;
    }

    navigator.geolocation.getCurrentPosition(
      (position) => {
        setStartPoint({
          name: "Current Location",
          lat: position.coords.latitude,
          lon: position.coords.longitude
        });

        setLocationStatus(
          `Location loaded: ${position.coords.latitude.toFixed(6)}, ${position.coords.longitude.toFixed(6)}`
        );
      },
      (error) => {
        setLocationStatus("");
        setErrorMessage(`Location error: ${error.message}`);
      },
      {
        enableHighAccuracy: true,
        timeout: 10000,
        maximumAge: 0
      }
    );
  };

  const validateBasicInputs = () => {
    if (!isValidLatLon(startPoint.lat, startPoint.lon)) {
      return "Start latitude and longitude must be valid numbers.";
    }

    if (Number(departureTime) < 0 || Number(departureTime) > 23) {
      return "Departure time must be between 0 and 23.";
    }

    if (Number(speed) <= 0) {
      return "Speed must be positive.";
    }

    if (Number(mapMarginM) < 500) {
      return "Map margin must be at least 500 meters.";
    }

    const selectedCount = destinations.filter(
      (destination) => destination.selected
    ).length;

    if (selectedCount === 0) {
      return "Check at least one destination.";
    }

    for (let i = 0; i < destinations.length; i++) {
      const destination = destinations[i];

      if (!destination.query.trim()) {
        return `Destination ${i + 1}: Destination cannot be empty.`;
      }

      if (Number(destination.visit_duration) < 0) {
        return `${destination.query}: Visit Duration cannot be negative.`;
      }
    }

    return "";
  };

  const resolvePlaces = async () => {
    setErrorMessage("");

    const validationError = validateBasicInputs();

    if (validationError) {
      setErrorMessage(validationError);
      return;
    }

    const requestBody = {
      destinations: destinations.map((destination) => ({
        query: destination.query,
        selected: Boolean(destination.selected)
      })),
      search_area: searchArea
    };

    try {
      setIsResolving(true);

      const response = await axios.post(RESOLVE_PLACES_API_URL, requestBody);
      const resolvedPlaces = response.data.places || [];

      const newDestinations = destinations.map((destination) => {
        if (!destination.selected) {
          return destination;
        }

        const resolved = resolvedPlaces.find(
          (place) => place.query === destination.query
        );

        if (!resolved) {
          return {
            ...destination,
            resolved: false,
            open_time_label: "Unknown",
            close_time_label: "Unknown"
          };
        }

        return {
          ...destination,
          resolved: Boolean(resolved.resolved),
          display_name: resolved.display_name || "",
          lat: resolved.lat,
          lon: resolved.lon,
          opening_hours_raw: resolved.opening_hours_raw || null,
          open_time: resolved.open_time,
          close_time: resolved.close_time,
          open_time_label: resolved.open_time_label || "Unknown",
          close_time_label: resolved.close_time_label || "Unknown"
        };
      });

      setDestinations(newDestinations);
    } catch (error) {
      setErrorMessage(String(error));
    } finally {
      setIsResolving(false);
    }
  };

  const buildRequestBody = () => {
    const cleanDestinations = destinations.map((destination) => ({
      name: destination.query,
      query: destination.query,
      open_time: destination.open_time,
      close_time: destination.close_time,
      visit_duration: Number(destination.visit_duration),
      selected: Boolean(destination.selected),
      lat: destination.lat,
      lon: destination.lon
    }));

    return {
      start: {
        name: startPoint.name,
        lat: Number(startPoint.lat),
        lon: Number(startPoint.lon)
      },
      destinations: cleanDestinations,
      departure_time: Number(departureTime),
      optimization_target: optimizationTarget,
      network_type: networkType,
      speed_km_per_hour: Number(speed),
      search_area: searchArea,
      map_margin_m: Number(mapMarginM)
    };
  };

  const planRoute = async () => {
    setErrorMessage("");

    const validationError = validateBasicInputs();

    if (validationError) {
      setErrorMessage(validationError);
      return;
    }

    const unresolvedSelected = destinations.some((destination) => {
      return destination.selected && !destination.resolved;
    });

    if (unresolvedSelected) {
      setErrorMessage("Resolve places before planning the route.");
      return;
    }

    const requestBody = buildRequestBody();

    try {
      setIsLoading(true);

      const response = await axios.post(PLAN_ROUTE_API_URL, requestBody);
      setResult(response.data);

      if (!response.data.feasible) {
        setErrorMessage(response.data.message);
      }
    } catch (error) {
      setErrorMessage(String(error));
    } finally {
      setIsLoading(false);
    }
  };

  const busy = isLoading || isResolving;

  return (
    <div className="app">
      <header className="page-header">
        <div>
          <h1>Optimal Travel Route Planner</h1>
          <p>
            Real-map route planner using browser geolocation, OpenStreetMap,
            FastAPI, OSMnx, and NetworkX.
          </p>
        </div>
      </header>

      <main className="layout">
        <section className="panel input-panel">
          <h2>Trip Settings</h2>

          <div className="form-grid settings-grid">
            <label>
              Departure Time
              <input
                type="number"
                min="0"
                max="23"
                step="1"
                value={departureTime}
                onChange={(event) => setDepartureTime(Number(event.target.value))}
                disabled={busy}
              />
            </label>

            <label>
              Speed [km/hour]
              <input
                type="number"
                min="0.1"
                step="0.1"
                value={speed}
                onChange={(event) => setSpeed(Number(event.target.value))}
                disabled={busy}
              />
            </label>

            <label>
              Optimization Target
              <select
                value={optimizationTarget}
                onChange={(event) => setOptimizationTarget(event.target.value)}
                disabled={busy}
              >
                <option value="time">Earliest Return Time</option>
                <option value="distance">Shortest Total Distance</option>
              </select>
            </label>

            <label>
              Network Type
              <select
                value={networkType}
                onChange={(event) => setNetworkType(event.target.value)}
                disabled={busy}
              >
                <option value="walk">Walk</option>
                <option value="drive">Drive</option>
                <option value="bike">Bike</option>
              </select>
            </label>

            <label>
              Search Area
              <input
                type="text"
                value={searchArea}
                onChange={(event) => setSearchArea(event.target.value)}
                disabled={busy}
              />
            </label>

            <label>
              Map Margin [m]
              <input
                type="number"
                min="500"
                step="500"
                value={mapMarginM}
                onChange={(event) => setMapMarginM(Number(event.target.value))}
                disabled={busy}
              />
            </label>
          </div>

          <h2>Start Point</h2>

          <div className="location-row">
            <button onClick={useMyLocation} disabled={busy}>
              Use My Location
            </button>

            {locationStatus && (
              <span className="status-text">
                {locationStatus}
              </span>
            )}
          </div>

          <div className="form-grid start-grid">
            <label>
              Start Point
              <input
                type="text"
                value={startPoint.name}
                onChange={(event) => updateStartPoint("name", event.target.value)}
                disabled={busy}
              />
            </label>

            <label>
              Latitude [deg]
              <input
                type="number"
                step="0.000001"
                value={startPoint.lat}
                onChange={(event) => updateStartPoint("lat", event.target.value)}
                disabled={busy}
              />
            </label>

            <label>
              Longitude [deg]
              <input
                type="number"
                step="0.000001"
                value={startPoint.lon}
                onChange={(event) => updateStartPoint("lon", event.target.value)}
                disabled={busy}
              />
            </label>
          </div>

          <div className="section-title-row">
            <h2>Destinations</h2>

            <div className="section-button-group">
              <button onClick={addDestination} disabled={busy}>
                Add Destination
              </button>

              <button onClick={resolvePlaces} disabled={busy}>
                {isResolving ? "Resolving..." : "Resolve Places"}
              </button>
            </div>
          </div>

          <div className="destinations-table-wrapper">
            <table className="destinations-table">
              <thead>
                <tr>
                  <th>Check</th>
                  <th>Destination</th>
                  <th>Open Time</th>
                  <th>Close Time</th>
                  <th>Visit Duration [hour]</th>
                  <th>Status</th>
                  <th></th>
                </tr>
              </thead>

              <tbody>
                {destinations.map((destination, index) => (
                  <tr key={index}>
                    <td>
                      <input
                        type="checkbox"
                        checked={destination.selected}
                        disabled={busy}
                        onChange={(event) =>
                          updateDestination(index, "selected", event.target.checked)
                        }
                      />
                    </td>

                    <td>
                      <input
                        type="text"
                        value={destination.query}
                        disabled={busy}
                        onChange={(event) =>
                          updateDestination(index, "query", event.target.value)
                        }
                      />

                      {destination.display_name && (
                        <div className="resolved-name">
                          {destination.display_name}
                        </div>
                      )}
                    </td>

                    <td className="time-cell">
                      {destination.open_time_label || "Unknown"}
                    </td>

                    <td className="time-cell">
                      {destination.close_time_label || "Unknown"}
                    </td>

                    <td>
                      <input
                        type="number"
                        min="0"
                        step="0.5"
                        value={destination.visit_duration}
                        disabled={busy}
                        onChange={(event) =>
                          updateDestination(index, "visit_duration", event.target.value)
                        }
                      />
                    </td>

                    <td>
                      {destination.resolved ? (
                        <span className="status-pill resolved">Resolved</span>
                      ) : (
                        <span className="status-pill unresolved">Unresolved</span>
                      )}
                    </td>

                    <td>
                      <button
                        className="small-button danger-button"
                        disabled={busy}
                        onClick={() => deleteDestination(index)}
                      >
                        Delete
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <p className="field-note">
            Destination is used for geocoding. Use a precise value such as
            "Michigan Stadium, Ann Arbor, Michigan, USA".
          </p>

          <p className="field-note">
            Open Time and Close Time are read from OpenStreetMap opening_hours
            when available. If unavailable, they are shown as Unknown and the
            backend uses a full-day fallback for planning.
          </p>

          <div className="button-row">
            <button
              className="primary-button"
              onClick={planRoute}
              disabled={busy}
            >
              {isLoading ? "Planning..." : "Plan Real Route"}
            </button>
          </div>

          {errorMessage && (
            <div className="error-box">
              {errorMessage}
            </div>
          )}
        </section>

        <section className="panel result-panel">
          <h2>Output</h2>

          <RealMap
            startPoint={startPoint}
            destinations={destinations}
            result={result}
            isLoading={isLoading || isResolving}
          />

          {!result && !isLoading && !isResolving && (
            <p className="muted-text">
              Resolve places first, then click Plan Real Route.
            </p>
          )}

          {isResolving && (
            <p className="muted-text">
              Resolving destinations and attempting to read OpenStreetMap opening_hours.
            </p>
          )}

          {isLoading && (
            <p className="muted-text">
              Backend is loading OSM data and computing the optimal route.
            </p>
          )}

          {result && (
            <div className="result-block">
              <h3>Route Result</h3>

              <p>
                <strong>Feasible:</strong> {String(result.feasible)}
              </p>

              <p>
                <strong>Message:</strong> {result.message}
              </p>

              {result.feasible && (
                <>
                  <p>
                    <strong>Route:</strong>{" "}
                    {result.route_order.join(" → ")}
                  </p>

                  <p>
                    <strong>Departure:</strong>{" "}
                    {result.departure_time_string}
                  </p>

                  <p>
                    <strong>Return:</strong>{" "}
                    {result.return_time_string}
                  </p>

                  <p>
                    <strong>Total Distance:</strong>{" "}
                    {result.total_distance_km.toFixed(2)} km
                  </p>

                  <h3>Schedule</h3>

                  <div className="result-table-wrapper">
                    <table className="result-table">
                      <thead>
                        <tr>
                          <th>Point</th>
                          <th>Arrival</th>
                          <th>Visit Start</th>
                          <th>Leave</th>
                          <th>Travel</th>
                          <th>Distance</th>
                        </tr>
                      </thead>

                      <tbody>
                        {result.schedule.map((item, index) => (
                          <tr key={index}>
                            <td>{item.name}</td>
                            <td>{item.arrival_time_string}</td>
                            <td>{item.start_visit_time_string || "-"}</td>
                            <td>{item.leave_time_string}</td>
                            <td>{item.travel_time.toFixed(2)} h</td>
                            <td>{item.distance_km.toFixed(2)} km</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>

                  <h3>Geometry Summary</h3>

                  <p className="muted-text">
                    Route geometry points: {result.geometry.length}
                  </p>
                </>
              )}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}

export default App;