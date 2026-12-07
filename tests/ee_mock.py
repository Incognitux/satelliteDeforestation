"""Reusable offline mock for the Google Earth Engine (`ee`) Python API.

Provides deterministic, stateful-enough mock objects for `ee.Image`,
`ee.ImageCollection`, `ee.Geometry`, `ee.Feature`, `ee.FeatureCollection`,
`ee.Filter`, `ee.Reducer`, `ee.Terrain`, `ee.Dictionary`, `ee.Number`,
`ee.Kernel`, `ee.Algorithms`, and `ee.batch` so unit and integration tests
run completely offline without Earth Engine authentication.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple


class MockCallTracker:
    """Records `.getInfo()`, `.getMapId()`, and `.sampleRectangle()` invocations."""

    def __init__(self) -> None:
        self.get_info_calls: int = 0
        self.get_map_id_calls: int = 0
        self.sample_rectangle_calls: int = 0
        self.sample_regions_calls: int = 0
        self.initialize_calls: List[Optional[str]] = []
        self.export_tasks: List["MockExportTask"] = []
        self.operations: List[Tuple[str, Any]] = []

    def reset(self) -> None:
        self.get_info_calls = 0
        self.get_map_id_calls = 0
        self.sample_rectangle_calls = 0
        self.sample_regions_calls = 0
        self.initialize_calls.clear()
        self.export_tasks.clear()
        self.operations.clear()


def _resolve_value(val: Any) -> Any:
    if isinstance(val, MockEEObject):
        return val._eval_info()
    if isinstance(val, dict):
        return {k: _resolve_value(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_resolve_value(v) for v in val]
    return val


def _extract_coords(geom_dict: Dict[str, Any]) -> List[List[float]]:
    coords = geom_dict.get("coordinates")
    pts: List[List[float]] = []

    def _walk(node: Any) -> None:
        if isinstance(node, (list, tuple)) and node:
            if isinstance(node[0], (int, float)):
                pts.append([float(node[0]), float(node[1])])
            else:
                for child in node:
                    _walk(child)

    if coords is not None:
        _walk(coords)
    return pts


def _haversine_m(p1: List[float], p2: List[float]) -> float:
    r_m = 6371000.0
    lat1, lat2 = math.radians(p1[1]), math.radians(p2[1])
    dlat = math.radians(p2[1] - p1[1])
    dlon = math.radians(p2[0] - p1[0])
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    )
    return r_m * 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


class MockEEObject:
    """Base class for mock EE computed objects."""

    _ee_owner: Optional["MockEEModule"] = None

    def __init__(
        self,
        tracker: Optional[MockCallTracker] = None,
        info_value: Any = None,
    ) -> None:
        if tracker is None and self._ee_owner is not None:
            tracker = self._ee_owner.tracker
        self._tracker = tracker
        self._info_value = info_value

    def _eval_info(self) -> Any:
        return _resolve_value(self._info_value)

    def getInfo(self) -> Any:
        if self._tracker is not None:
            self._tracker.get_info_calls += 1
        return self._eval_info()


class MockNumber(MockEEObject):
    """Mock `ee.Number` supporting arithmetic and comparisons."""

    def __init__(self, value: Any, tracker: Optional[MockCallTracker] = None) -> None:
        raw = value.value if isinstance(value, MockNumber) else float(value)
        super().__init__(tracker=tracker, info_value=float(raw))
        self.value = float(raw)

    def _make(self, val: float) -> "MockNumber":
        cls = self._ee_owner.Number if self._ee_owner is not None else MockNumber
        return cls(val)

    def _num(self, other: Any) -> float:
        return float(other.value) if isinstance(other, MockNumber) else float(other)

    def divide(self, other: Any) -> "MockNumber":
        denom = self._num(other)
        return self._make(self.value / denom if denom else 0.0)

    def multiply(self, other: Any) -> "MockNumber":
        return self._make(self.value * self._num(other))

    def add(self, other: Any) -> "MockNumber":
        return self._make(self.value + self._num(other))

    def subtract(self, other: Any) -> "MockNumber":
        return self._make(self.value - self._num(other))

    def pow(self, other: Any) -> "MockNumber":
        return self._make(self.value ** self._num(other))

    def sqrt(self) -> "MockNumber":
        return self._make(math.sqrt(max(0.0, self.value)))

    def max(self, other: Any) -> "MockNumber":
        return self._make(max(self.value, self._num(other)))

    def min(self, other: Any) -> "MockNumber":
        return self._make(min(self.value, self._num(other)))

    def gte(self, other: Any) -> "MockNumber":
        return self._make(1.0 if self.value >= self._num(other) else 0.0)

    def lte(self, other: Any) -> "MockNumber":
        return self._make(1.0 if self.value <= self._num(other) else 0.0)

    def gt(self, other: Any) -> "MockNumber":
        return self._make(1.0 if self.value > self._num(other) else 0.0)

    def lt(self, other: Any) -> "MockNumber":
        return self._make(1.0 if self.value < self._num(other) else 0.0)

    def eq(self, other: Any) -> "MockNumber":
        return self._make(1.0 if self.value == self._num(other) else 0.0)

    def And(self, other: Any) -> "MockNumber":
        return self._make(1.0 if (self.value and self._num(other)) else 0.0)

    def Or(self, other: Any) -> "MockNumber":
        return self._make(1.0 if (self.value or self._num(other)) else 0.0)


class MockDictionary(MockEEObject):
    """Mock `ee.Dictionary` resolving nested mock objects on `.getInfo()`."""

    def __init__(
        self,
        data: Optional[Dict[str, Any]] = None,
        tracker: Optional[MockCallTracker] = None,
    ) -> None:
        super().__init__(tracker=tracker, info_value=data or {})
        self._data: Dict[str, Any] = dict(data or {})

    def get(self, key: str, default: Any = None) -> Any:
        num_cls = self._ee_owner.Number if self._ee_owner is not None else MockNumber
        if key in self._data:
            val = self._data[key]
            if isinstance(val, (int, float)):
                return num_cls(float(val))
            return val
        return num_cls(0.0) if default is None else default


class MockGeometry(MockEEObject):
    """Mock `ee.Geometry` with realistic bounds, area, and line length calculations."""

    def __init__(
        self,
        geojson: Dict[str, Any],
        proj: Any = None,
        geodesic: Any = None,
        tracker: Optional[MockCallTracker] = None,
    ) -> None:
        super().__init__(tracker=tracker, info_value=geojson)
        self.geojson = geojson

    def _make_geom(self, geojson: Dict[str, Any]) -> "MockGeometry":
        cls = self._ee_owner.Geometry if self._ee_owner is not None else MockGeometry
        return cls(geojson)

    def _make_num(self, value: float) -> MockNumber:
        cls = self._ee_owner.Number if self._ee_owner is not None else MockNumber
        return cls(value)

    def bounds(self, maxError: Any = None, proj: Any = None) -> "MockGeometry":
        pts = _extract_coords(self.geojson)
        if not pts:
            ring = [[77.0, 20.0], [77.1, 20.0], [77.1, 20.1], [77.0, 20.1], [77.0, 20.0]]
        else:
            lons = [p[0] for p in pts]
            lats = [p[1] for p in pts]
            min_lon, max_lon = min(lons), max(lons)
            min_lat, max_lat = min(lats), max(lats)
            ring = [
                [min_lon, min_lat],
                [max_lon, min_lat],
                [max_lon, max_lat],
                [min_lon, max_lat],
                [min_lon, min_lat],
            ]
        return self._make_geom({"type": "Polygon", "coordinates": [ring]})

    def area(self, maxError: Any = None, proj: Any = None) -> MockNumber:
        pts = _extract_coords(self.geojson)
        if len(pts) < 3:
            return self._make_num(1000000.0)
        lons = [p[0] for p in pts]
        lats = [p[1] for p in pts]
        mid_lat = (min(lats) + max(lats)) / 2.0
        w_m = max(100.0, (max(lons) - min(lons)) * 111320.0 * math.cos(math.radians(mid_lat)))
        h_m = max(100.0, (max(lats) - min(lats)) * 111320.0)
        return self._make_num(w_m * h_m)

    def perimeter(self, maxError: Any = None, proj: Any = None) -> MockNumber:
        pts = _extract_coords(self.geojson)
        if len(pts) < 2:
            return self._make_num(400.0)
        total = 0.0
        for i in range(len(pts) - 1):
            total += _haversine_m(pts[i], pts[i + 1])
        return self._make_num(max(1.0, total))

    def length(self, maxError: Any = None, proj: Any = None) -> MockNumber:
        pts = _extract_coords(self.geojson)
        if len(pts) < 2:
            return self._make_num(0.0)
        total = 0.0
        for i in range(len(pts) - 1):
            total += _haversine_m(pts[i], pts[i + 1])
        return self._make_num(total)

    def buffer(self, distance: float, maxError: Any = None) -> "MockGeometry":
        pts = _extract_coords(self.geojson)
        if not pts:
            return self._make_geom(self.geojson)
        lons = [p[0] for p in pts]
        lats = [p[1] for p in pts]
        mid_lat = (min(lats) + max(lats)) / 2.0
        dlat = float(distance) / 111320.0
        dlon = float(distance) / max(1.0, 111320.0 * math.cos(math.radians(mid_lat)))
        min_lon = max(68.0, min(lons) - dlon)
        max_lon = min(98.0, max(lons) + dlon)
        min_lat = max(6.0, min(lats) - dlat)
        max_lat = min(38.0, max(lats) + dlat)
        ring = [
            [min_lon, min_lat],
            [max_lon, min_lat],
            [max_lon, max_lat],
            [min_lon, max_lat],
            [min_lon, min_lat],
        ]
        return self._make_geom({"type": "Polygon", "coordinates": [ring]})

    def centroid(self, maxError: Any = None) -> "MockGeometry":
        pts = _extract_coords(self.geojson)
        if not pts:
            return self._make_geom({"type": "Point", "coordinates": [77.5, 20.5]})
        avg_lon = sum(p[0] for p in pts) / len(pts)
        avg_lat = sum(p[1] for p in pts) / len(pts)
        return self._make_geom({"type": "Point", "coordinates": [avg_lon, avg_lat]})

    def coordinates(self) -> MockEEObject:
        return MockEEObject(self._tracker, self.geojson.get("coordinates", []))

    def union(self, right: Any = None, maxError: Any = None) -> "MockGeometry":
        return self._make_geom(self.geojson)

    def intersection(self, right: Any = None, maxError: Any = None) -> "MockGeometry":
        return self._make_geom(self.geojson)

    def difference(self, right: Any = None, maxError: Any = None) -> "MockGeometry":
        return self._make_geom(self.geojson)


class MockFeature(MockEEObject):
    """Mock `ee.Feature`."""

    def __init__(
        self,
        geometry: Any = None,
        properties: Optional[Dict[str, Any]] = None,
        tracker: Optional[MockCallTracker] = None,
    ) -> None:
        geom_cls = self._ee_owner.Geometry if self._ee_owner is not None else MockGeometry
        self._geom = (
            geometry
            if isinstance(geometry, MockGeometry)
            else geom_cls(geometry or {"type": "Point", "coordinates": [77.5, 20.5]})
        )
        self._props = dict(properties or {})
        super().__init__(
            tracker=tracker,
            info_value={
                "type": "Feature",
                "geometry": self._geom.geojson,
                "properties": self._props,
            },
        )

    def geometry(self) -> MockGeometry:
        return self._geom

    def set(self, key_or_dict: Any, value: Any = None) -> "MockFeature":
        new_props = dict(self._props)
        if isinstance(key_or_dict, dict):
            new_props.update(key_or_dict)
        else:
            new_props[str(key_or_dict)] = value
        cls = self._ee_owner.Feature if self._ee_owner is not None else MockFeature
        return cls(self._geom, new_props)

    def get(self, key: str) -> Any:
        return self._props.get(key)


class MockImage(MockEEObject):
    """Chainable mock `ee.Image` with configurable reduction and sampling payloads."""

    def __init__(
        self,
        source: Any = "constant",
        bands: Optional[List[str]] = None,
        tracker: Optional[MockCallTracker] = None,
        reduce_region_fn: Optional[Callable[[List[str], Any], Dict[str, Any]]] = None,
        sample_rectangle_fn: Optional[Callable[[Any], Dict[str, Any]]] = None,
        sample_regions_fn: Optional[Callable[[Any], Dict[str, Any]]] = None,
        map_id_fn: Optional[Callable[[Any], Dict[str, Any]]] = None,
    ) -> None:
        super().__init__(tracker=tracker, info_value={})
        self.source = source
        self.bands = list(bands or ["constant"])
        self._reduce_region_fn = reduce_region_fn
        self._sample_rectangle_fn = sample_rectangle_fn
        self._sample_regions_fn = sample_regions_fn
        self._map_id_fn = map_id_fn

    def _clone(self, bands: Optional[List[str]] = None, op: Optional[Tuple[str, Any]] = None) -> "MockImage":
        if self._tracker is not None and op is not None:
            self._tracker.operations.append(op)
        cls = self._ee_owner.Image if self._ee_owner is not None else MockImage
        return cls(
            source=self.source,
            bands=bands if bands is not None else self.bands,
        )

    def select(self, selectors: Any, *args: Any) -> "MockImage":
        if isinstance(selectors, (list, tuple)):
            new_bands = [str(s) for s in selectors]
        elif isinstance(selectors, int):
            new_bands = [self.bands[selectors]] if selectors < len(self.bands) else ["b0"]
        else:
            new_bands = [str(selectors)]
        return self._clone(bands=new_bands, op=("select", selectors))

    def rename(self, names: Any) -> "MockImage":
        if isinstance(names, (list, tuple)):
            new_bands = [str(n) for n in names]
        else:
            new_bands = [str(names)]
        return self._clone(bands=new_bands, op=("rename", names))

    def clip(self, geometry: Any) -> "MockImage":
        return self._clone(op=("clip", geometry))

    def gte(self, other: Any) -> "MockImage":
        return self._clone(op=("gte", other))

    def lte(self, other: Any) -> "MockImage":
        return self._clone(op=("lte", other))

    def gt(self, other: Any) -> "MockImage":
        return self._clone(op=("gt", other))

    def lt(self, other: Any) -> "MockImage":
        return self._clone(op=("lt", other))

    def eq(self, other: Any) -> "MockImage":
        return self._clone(op=("eq", other))

    def neq(self, other: Any) -> "MockImage":
        return self._clone(op=("neq", other))

    def And(self, other: Any) -> "MockImage":
        return self._clone(op=("And", other))

    def Or(self, other: Any) -> "MockImage":
        return self._clone(op=("Or", other))

    def Not(self) -> "MockImage":
        return self._clone(op=("Not", None))

    def bitwiseAnd(self, other: Any) -> "MockImage":
        return self._clone(op=("bitwiseAnd", other))

    def multiply(self, other: Any) -> "MockImage":
        return self._clone(op=("multiply", other))

    def divide(self, other: Any) -> "MockImage":
        return self._clone(op=("divide", other))

    def add(self, other: Any) -> "MockImage":
        return self._clone(op=("add", other))

    def subtract(self, other: Any) -> "MockImage":
        return self._clone(op=("subtract", other))

    def min(self, other: Any) -> "MockImage":
        return self._clone(op=("min", other))

    def max(self, other: Any) -> "MockImage":
        return self._clone(op=("max", other))

    def where(self, test: Any, value: Any) -> "MockImage":
        return self._clone(op=("where", (test, value)))

    def updateMask(self, mask: Any) -> "MockImage":
        return self._clone(op=("updateMask", mask))

    def unmask(self, value: Any = 0, sameFootprint: bool = True) -> "MockImage":
        return self._clone(op=("unmask", value))

    def selfMask(self) -> "MockImage":
        return self._clone(op=("selfMask", None))

    def toFloat(self) -> "MockImage":
        return self._clone(op=("toFloat", None))

    def toInt(self) -> "MockImage":
        return self._clone(op=("toInt", None))

    def toByte(self) -> "MockImage":
        return self._clone(op=("toByte", None))

    def byte(self) -> "MockImage":
        return self._clone(op=("byte", None))

    def paint(self, featureCollection: Any, color: Any = 0, width: Any = None) -> "MockImage":
        return self._clone(op=("paint", (featureCollection, color)))

    def normalizedDifference(self, bandNames: Optional[List[str]] = None) -> "MockImage":
        return self._clone(bands=["nd"], op=("normalizedDifference", bandNames))

    def connectedComponents(self, connectedness: Any = None, maxSize: int = 256) -> "MockImage":
        return self._clone(bands=self.bands + ["labels"], op=("connectedComponents", maxSize))

    def connectedPixelCount(self, maxSize: int = 100, eightConnected: bool = True) -> "MockImage":
        return self._clone(op=("connectedPixelCount", maxSize))

    def reduceResolution(self, reducer: Any = None, bestEffort: bool = False, maxPixels: int = 65536) -> "MockImage":
        return self._clone(op=("reduceResolution", maxPixels))

    def reproject(self, crs: Any = None, crsTransform: Any = None, scale: Any = None) -> "MockImage":
        return self._clone(op=("reproject", (crs, scale)))

    def reduceRegion(
        self,
        reducer: Any = None,
        geometry: Any = None,
        scale: Any = None,
        maxPixels: Any = None,
        bestEffort: bool = False,
        **kwargs: Any,
    ) -> MockDictionary:
        if self._tracker is not None:
            self._tracker.operations.append(("reduceRegion", list(self.bands)))
        if self._reduce_region_fn is not None:
            data = self._reduce_region_fn(self.bands, geometry)
        else:
            data = {b: 100.0 for b in self.bands}
        dict_cls = self._ee_owner.Dictionary if self._ee_owner is not None else MockDictionary
        return dict_cls(data)

    def reduceRegions(
        self,
        collection: Any = None,
        reducer: Any = None,
        scale: Any = None,
        **kwargs: Any,
    ) -> "MockFeatureCollection":
        feat_cls = self._ee_owner.Feature if self._ee_owner is not None else MockFeature
        fc_cls = self._ee_owner.FeatureCollection if self._ee_owner is not None else MockFeatureCollection
        if isinstance(collection, MockFeatureCollection):
            features = [f.set({"mean": 1.0}) for f in collection._features]
        else:
            features = [feat_cls(properties={"mean": 1.0})]
        return fc_cls(features)

    def reduceToVectors(self, **kwargs: Any) -> "MockFeatureCollection":
        geom_cls = self._ee_owner.Geometry if self._ee_owner is not None else MockGeometry
        feat_cls = self._ee_owner.Feature if self._ee_owner is not None else MockFeature
        fc_cls = self._ee_owner.FeatureCollection if self._ee_owner is not None else MockFeatureCollection
        geom = geom_cls(
            {
                "type": "Polygon",
                "coordinates": [[[77.1, 20.1], [77.11, 20.1], [77.11, 20.11], [77.1, 20.11], [77.1, 20.1]]],
            }
        )
        return fc_cls([feat_cls(geom, {"patch_id": 1})])

    def sampleRectangle(
        self,
        region: Any = None,
        properties: Any = None,
        defaultValue: Any = 0,
    ) -> MockEEObject:
        if self._tracker is not None:
            self._tracker.sample_rectangle_calls += 1
        if self._sample_rectangle_fn is not None:
            payload = self._sample_rectangle_fn(region)
        else:
            payload = {
                "properties": {
                    "cost": [[1.0, 1.0, 1.0], [1.0, 1.0, 1.0], [1.0, 1.0, 1.0]],
                    "slope": [[0.5, 0.5, 0.5], [0.5, 0.5, 0.5], [0.5, 0.5, 0.5]],
                }
            }
        return MockEEObject(self._tracker, payload)

    def sampleRegions(
        self,
        collection: Any = None,
        properties: Any = None,
        scale: Any = None,
        geometries: bool = False,
        **kwargs: Any,
    ) -> MockEEObject:
        if self._tracker is not None:
            self._tracker.sample_regions_calls += 1
        if self._sample_regions_fn is not None:
            payload = self._sample_regions_fn(collection)
        else:
            feats = []
            if isinstance(collection, MockFeatureCollection):
                for idx, feat in enumerate(collection._features):
                    props = dict(feat._props)
                    props.setdefault("predicted_label", 1 if idx % 2 == 0 else 0)
                    feats.append({"type": "Feature", "properties": props})
            payload = {"type": "FeatureCollection", "features": feats}
        return MockEEObject(self._tracker, payload)

    def getMapId(self, vis_params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if self._tracker is not None:
            self._tracker.get_map_id_calls += 1
        if self._map_id_fn is not None:
            return self._map_id_fn(vis_params)
        return {
            "mapid": "projects/mock/maps/abc123",
            "token": "mock_token_xyz",
            "tile_fetcher": type(
                "MockTileFetcher",
                (),
                {"url_format": "https://earthengine.googleapis.com/v1/mock/{z}/{x}/{y}"},
            )(),
        }


class MockImageCollection(MockEEObject):
    """Mock `ee.ImageCollection`."""

    def __init__(
        self,
        source: Any = None,
        tracker: Optional[MockCallTracker] = None,
        image_kwargs: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(tracker=tracker, info_value={"type": "ImageCollection", "features": []})
        self.source = source
        self._image_kwargs = dict(image_kwargs or {})

    def _make_img(self, bands: List[str]) -> MockImage:
        img_cls = self._ee_owner.Image if self._ee_owner is not None else MockImage
        return img_cls(source=self.source, bands=bands)

    def filterBounds(self, geometry: Any) -> "MockImageCollection":
        return self

    def filterDate(self, start: str, end: str) -> "MockImageCollection":
        return self

    def filter(self, filt: Any) -> "MockImageCollection":
        return self

    def map(self, func: Callable[[MockImage], Any]) -> "MockImageCollection":
        func(self._make_img(["B4", "B8", "QA60", "SCL"]))
        return self

    def median(self) -> MockImage:
        return self._make_img(["B4", "B8"])

    def mode(self) -> MockImage:
        return self._make_img(["label"])

    def sum(self) -> MockImage:
        return self._make_img(["loss_count"])


class MockFeatureCollection(MockEEObject):
    """Mock `ee.FeatureCollection`."""

    def __init__(
        self,
        source: Any = None,
        tracker: Optional[MockCallTracker] = None,
        info_override: Optional[Dict[str, Any]] = None,
        array_overrides: Optional[Dict[str, List[Any]]] = None,
    ) -> None:
        feat_cls = self._ee_owner.Feature if self._ee_owner is not None else MockFeature
        self._features: List[MockFeature] = []
        if isinstance(source, dict) and source.get("type") == "FeatureCollection":
            for f in source.get("features", []):
                self._features.append(feat_cls(f.get("geometry"), f.get("properties")))
        elif isinstance(source, list):
            for item in source:
                if isinstance(item, MockFeature):
                    self._features.append(item)
                elif isinstance(item, dict):
                    self._features.append(feat_cls(item.get("geometry"), item.get("properties")))
        self._info_override = info_override
        self._array_overrides = dict(array_overrides or {})
        info_val = info_override if info_override is not None else {
            "type": "FeatureCollection",
            "features": [f._eval_info() for f in self._features],
        }
        super().__init__(tracker=tracker, info_value=info_val)

    def filter(self, filt: Any) -> "MockFeatureCollection":
        return self

    def filterBounds(self, geometry: Any) -> "MockFeatureCollection":
        return self

    def limit(self, count: int, *args: Any) -> "MockFeatureCollection":
        cls = self._ee_owner.FeatureCollection if self._ee_owner is not None else MockFeatureCollection
        return cls(self._features[:count])

    def sort(self, prop: str, ascending: bool = True) -> "MockFeatureCollection":
        return self

    def map(self, func: Callable[[MockFeature], MockFeature]) -> "MockFeatureCollection":
        mapped = [func(f) for f in self._features]
        cls = self._ee_owner.FeatureCollection if self._ee_owner is not None else MockFeatureCollection
        return cls(mapped)

    def geometry(self) -> MockGeometry:
        if self._features:
            return self._features[0].geometry()
        geom_cls = self._ee_owner.Geometry if self._ee_owner is not None else MockGeometry
        return geom_cls({"type": "Point", "coordinates": [77.5, 20.5]})

    def reduceToImage(self, properties: List[str], reducer: Any) -> MockImage:
        img_cls = self._ee_owner.Image if self._ee_owner is not None else MockImage
        return img_cls(source="reduced_fc", bands=["first"])

    def aggregate_array(self, prop: str) -> MockEEObject:
        if prop in self._array_overrides:
            return MockEEObject(self._tracker, self._array_overrides[prop])
        vals = [f.get(prop) for f in self._features if f.get(prop) is not None]
        return MockEEObject(self._tracker, vals)

    def aggregate_sum(self, prop: str) -> MockNumber:
        total = 0.0
        for f in self._features:
            v = f.get(prop)
            if isinstance(v, MockNumber):
                total += v.value
            elif isinstance(v, (int, float)):
                total += float(v)
        num_cls = self._ee_owner.Number if self._ee_owner is not None else MockNumber
        return num_cls(total)

    def size(self) -> MockNumber:
        num_cls = self._ee_owner.Number if self._ee_owner is not None else MockNumber
        return num_cls(len(self._features))


class MockExportTask:
    """Mock GEE batch export task."""

    def __init__(self, task_id: str = "TASK_MOCK_1", description: str = "mock") -> None:
        self.id = task_id
        self.description = description
        self.started = False

    def start(self) -> None:
        self.started = True

    def status(self) -> Dict[str, Any]:
        return {"state": "COMPLETED", "description": self.description}


class MockEEModule:
    """Drop-in replacement object for the `ee` module in offline tests."""

    class EEException(Exception):
        pass

    def __init__(
        self,
        reduce_region_fn: Optional[Callable[[List[str], Any], Dict[str, Any]]] = None,
        sample_rectangle_fn: Optional[Callable[[Any], Dict[str, Any]]] = None,
        sample_regions_fn: Optional[Callable[[Any], Dict[str, Any]]] = None,
        map_id_fn: Optional[Callable[[Any], Dict[str, Any]]] = None,
        fc_factory: Optional[Callable[[Any], Optional[MockFeatureCollection]]] = None,
    ) -> None:
        self.tracker = MockCallTracker()
        self._reduce_region_fn = reduce_region_fn
        self._sample_rectangle_fn = sample_rectangle_fn
        self._sample_regions_fn = sample_regions_fn
        self._map_id_fn = map_id_fn
        self._fc_factory = fc_factory

        mock_self = self

        class _Image(MockImage):
            _ee_owner = mock_self

            def __init__(self, source: Any = "constant", bands: Optional[List[str]] = None) -> None:
                if isinstance(source, MockImage):
                    super().__init__(
                        source=source.source,
                        bands=source.bands,
                        tracker=mock_self.tracker,
                        reduce_region_fn=mock_self._reduce_region_fn,
                        sample_rectangle_fn=mock_self._sample_rectangle_fn,
                        sample_regions_fn=mock_self._sample_regions_fn,
                        map_id_fn=mock_self._map_id_fn,
                    )
                else:
                    super().__init__(
                        source=source,
                        bands=bands,
                        tracker=mock_self.tracker,
                        reduce_region_fn=mock_self._reduce_region_fn,
                        sample_rectangle_fn=mock_self._sample_rectangle_fn,
                        sample_regions_fn=mock_self._sample_regions_fn,
                        map_id_fn=mock_self._map_id_fn,
                    )

            @staticmethod
            def constant(val: Any) -> MockImage:
                return _Image(source=f"constant:{val}", bands=["constant"])

            @staticmethod
            def pixelArea() -> MockImage:
                return _Image(source="pixelArea", bands=["area"])

            @staticmethod
            def cat(images: Iterable[MockImage]) -> MockImage:
                bands: List[str] = []
                for im in images:
                    bands.extend(im.bands)
                return _Image(source="cat", bands=bands or ["constant"])

        class _ImageCollection(MockImageCollection):
            _ee_owner = mock_self

            def __init__(self, source: Any = None) -> None:
                super().__init__(source=source, tracker=mock_self.tracker)

        class _Geometry(MockGeometry):
            _ee_owner = mock_self

            def __init__(self, geojson: Dict[str, Any], proj: Any = None, geodesic: Any = None) -> None:
                super().__init__(geojson=geojson, proj=proj, geodesic=geodesic, tracker=mock_self.tracker)

            @staticmethod
            def Rectangle(coords: List[float], proj: Any = None, geodesic: Any = None) -> MockGeometry:
                w, s, e, n = [float(x) for x in coords]
                poly = {
                    "type": "Polygon",
                    "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]],
                }
                return _Geometry(poly)

            @staticmethod
            def LineString(coords: List[List[float]], proj: Any = None, geodesic: Any = None) -> MockGeometry:
                return _Geometry({"type": "LineString", "coordinates": coords})

            @staticmethod
            def Point(coords: List[float], proj: Any = None) -> MockGeometry:
                return _Geometry({"type": "Point", "coordinates": coords})

            @staticmethod
            def MultiPoint(coords: Any, proj: Any = None) -> MockGeometry:
                return _Geometry({"type": "MultiPoint", "coordinates": coords}, proj=proj)

            @staticmethod
            def Polygon(coords: Any, proj: Any = None, geodesic: Any = None) -> MockGeometry:
                return _Geometry({"type": "Polygon", "coordinates": coords})

        class _Feature(MockFeature):
            _ee_owner = mock_self

            def __init__(self, geom: Any = None, props: Optional[Dict[str, Any]] = None) -> None:
                super().__init__(geometry=geom, properties=props, tracker=mock_self.tracker)

        class _FeatureCollection(MockFeatureCollection):
            _ee_owner = mock_self

            def __new__(cls, source: Any = None) -> MockFeatureCollection:
                if mock_self._fc_factory is not None:
                    res = mock_self._fc_factory(source)
                    if res is not None:
                        res._tracker = mock_self.tracker
                        res._ee_owner = mock_self
                        return res
                return super().__new__(cls)

            def __init__(self, source: Any = None) -> None:
                if hasattr(self, "_features") and self._features is not None and mock_self._fc_factory is not None:
                    return
                super().__init__(source=source, tracker=mock_self.tracker)

        class _Dictionary(MockDictionary):
            _ee_owner = mock_self

            def __init__(self, data: Optional[Dict[str, Any]] = None) -> None:
                super().__init__(data=data, tracker=mock_self.tracker)

        class _Number(MockNumber):
            _ee_owner = mock_self

            def __init__(self, value: Any) -> None:
                super().__init__(value=value, tracker=mock_self.tracker)

        class _Filter:
            @staticmethod
            def eq(name: str, value: Any) -> Tuple[str, str, Any]:
                return ("eq", name, value)

            @staticmethod
            def lt(name: str, value: Any) -> Tuple[str, str, Any]:
                return ("lt", name, value)

        class _Reducer:
            @staticmethod
            def sum() -> str:
                return "Reducer.sum"

            @staticmethod
            def mean() -> str:
                return "Reducer.mean"

            @staticmethod
            def first() -> str:
                return "Reducer.first"

            @staticmethod
            def countDistinctNonNull() -> str:
                return "Reducer.countDistinctNonNull"

        class _Terrain:
            @staticmethod
            def slope(image: MockImage) -> MockImage:
                return _Image(source="slope", bands=["slope"])

        class _Kernel:
            @staticmethod
            def square(radius: int = 1) -> Tuple[str, int]:
                return ("square", radius)

        class _Algorithms:
            @staticmethod
            def If(condition: Any, true_val: Any, false_val: Any) -> Any:
                if isinstance(condition, MockNumber):
                    return true_val if condition.value else false_val
                if isinstance(condition, MockEEObject):
                    return true_val
                return true_val if condition else false_val

        class _BatchExportImage:
            @staticmethod
            def toCloudStorage(**kwargs: Any) -> MockExportTask:
                task = MockExportTask(
                    task_id=f"TASK_{len(mock_self.tracker.export_tasks) + 1}",
                    description=str(kwargs.get("description", "export")),
                )
                mock_self.tracker.export_tasks.append(task)
                return task

        class _BatchExport:
            image = _BatchExportImage

        class _Batch:
            Export = _BatchExport

        self.Image = _Image
        self.ImageCollection = _ImageCollection
        self.Geometry = _Geometry
        self.Feature = _Feature
        self.FeatureCollection = _FeatureCollection
        self.Dictionary = _Dictionary
        self.Number = _Number
        self.Filter = _Filter
        self.Reducer = _Reducer
        self.Terrain = _Terrain
        self.Kernel = _Kernel
        self.Algorithms = _Algorithms
        self.batch = _Batch

    def Initialize(self, project: Optional[str] = None, **kwargs: Any) -> None:
        self.tracker.initialize_calls.append(project)

    def Authenticate(self, **kwargs: Any) -> None:
        return None
